// Client-side command pattern matching, Tab completion candidates, and slot hints
// driven by `GET /api/commands` (offered commands, in-reach objects, possessives, players).

import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  builtinsOf,
  playersOf,
  possessivesOf,
  PRONOUN_POSSESSIVES,
  thingsInReach,
  type CommandList,
  type CommandScope,
  type ObjId,
  type OfferedCommand,
  type Possessives,
  type Ref,
  type ThingInReach,
} from "./moot";

/** Duration (ms) before reopening the command popup triggers a background refresh. */
export const STALE_MS = 30_000;
/** Debounce delay (ms) to coalesce bursts of room events or sent commands into one fetch. */
const SETTLE_MS = 150;

/**
 * Fetches and caches `GET /api/commands`, re-fetching when `room` changes.
 * `refresh()` re-fetches if older than `STALE_MS`; `askSoon()` schedules a
 * debounced refresh (e.g. after sending a command).
 */
export function useCommandList(room: unknown): {
  list: CommandList | null;
  refresh: () => void;
  askSoon: () => void;
} {
  const [list, setList] = useState<CommandList | null>(null);
  const fetched = useRef(0);
  const seq = useRef(0);
  const soon = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const ask = useCallback(() => {
    const n = ++seq.current;
    fetched.current = Date.now();
    api.commands().then(
      (found) => {
        if (n !== seq.current || !found || !Array.isArray(found.commands)) return;
        setList({
          commands: found.commands,
          builtins: builtinsOf(found.builtins),
          things: thingsInReach(found.things),
          possessives: possessivesOf(found.possessives),
          players: playersOf(found.players),
        });
      },
      () => {}, // Ignore errors (e.g. older servers without `/api/commands`).
    );
  }, []);

  useEffect(() => {
    const timer = setTimeout(ask, fetched.current === 0 ? 0 : SETTLE_MS);
    return () => clearTimeout(timer);
  }, [room, ask]);

  const refresh = useCallback(() => {
    if (Date.now() - fetched.current > STALE_MS) ask();
  }, [ask]);

  const askSoon = useCallback(() => {
    clearTimeout(soon.current);
    soon.current = setTimeout(ask, SETTLE_MS);
  }, [ask]);
  useEffect(() => () => clearTimeout(soon.current), []);

  return { list, refresh, askSoon };
}

/** Returns whether `char` is a standalone punctuation command prefix (like `"` or `:`, excluding `@_<>`). */
const isMark = (char: string) => char.length === 1 && /[!-/:-?[-^`{-~]/.test(char) && !"@_<>".includes(char);

/** Splits a pattern or typed line into its leading command word/mark and trailing arguments. */
export function splitWords(text: string): { word: string; rest: string[]; restText: string } {
  const trimmed = text.replace(/^\s+/, "");
  const first = trimmed[0] ?? "";
  const words = (restText: string) => ({ rest: restText ? restText.split(/\s+/) : [], restText });
  if (isMark(first)) {
    return { word: first, ...words(trimmed.slice(1).trim()) };
  }
  const at = trimmed.search(/\s/);
  if (at < 0) return { word: trimmed, rest: [], restText: "" };
  return { word: trimmed.slice(0, at), ...words(trimmed.slice(at).trim()) };
}

const isSlot = (element: string) => /^<[^<>]+>$/.test(element);

/**
 * Extracts the full command word and minimum abbreviation length (`*` marker,
 * e.g. `l*ook` -> `{ word: "look", cut: 1 }`) from `pattern`.
 */
export function commandWord(pattern: string): { word: string; cut: number } {
  const { word } = splitWords(pattern);
  const at = word.length > 1 ? word.indexOf("*") : -1;
  if (at < 0) return { word, cut: word.length };
  return { word: word.slice(0, at) + word.slice(at + 1), cut: at };
}

/** Returns whether `typed` matches `pattern`'s command word (full or valid `*`-abbreviated prefix). */
export function spells(pattern: string, typed: string): boolean {
  const { word, cut } = commandWord(pattern);
  const said = typed.toLowerCase();
  return said.length >= cut && said.length <= word.length && word.toLowerCase().startsWith(said);
}

/**
 * Returns whether `pattern` matches `typed` as a valid prefix, supporting
 * `*` abbreviations, `|` literal alternatives, `[optional]` tokens, and `<slot>` placeholders.
 */
export function fits(pattern: string, typed: string): boolean {
  const p = splitWords(pattern);
  const t = splitWords(typed);
  // Still typing the command word (no trailing whitespace or arguments).
  if (t.rest.length === 0 && !/\s$/.test(typed) && t.restText === "") {
    return commandWord(pattern).word.toLowerCase().startsWith(t.word.toLowerCase());
  }
  if (!spells(pattern, t.word)) return false;
  const words = /\s$/.test(typed) ? [...t.rest, ""] : t.rest; // Trailing space starts a new empty token.
  const go = (i: number, w: number): boolean => {
    if (w === words.length) return true;
    const last = w === words.length - 1;
    if (last && words[w] === "") return true;
    if (i === p.rest.length) return false;
    const element = p.rest[i];
    if (isSlot(element)) {
      if (element.endsWith("...>")) return true; // Rest-of-line slot consumes all remaining words.
      for (let n = 1; w + n <= words.length; n++) if (go(i + 1, w + n)) return true;
      return false;
    }
    const optional = /^\[[^[\]]+\]$/.test(element);
    const choices = (optional ? element.slice(1, -1) : element).toLowerCase().split("|");
    const said = words[w].toLowerCase();
    const typedHere = last ? choices.some((c) => c.startsWith(said)) : choices.includes(said) && go(i + 1, w + 1);
    return typedHere || (optional && go(i + 1, w));
  };
  return go(0, 0);
}

/** Extracts the slot name from `<name>` or `<name...>`. */
const slotName = (element: string) => element.slice(1, -1).replace(/\.\.\.$/, "");

/**
 * Returns the names of pattern slots that could match the trailing token of
 * `typed` (or the next slot if `typed` ends with whitespace).
 */
export function slotsAt(pattern: string, typed: string): string[] {
  const p = splitWords(pattern);
  const t = splitWords(typed);
  if (t.rest.length === 0 && !/\s$/.test(typed) && t.restText === "") return [];
  if (!spells(pattern, t.word)) return [];
  const words = /\s$/.test(typed) ? [...t.rest, ""] : t.rest;
  const found = new Set<string>();
  const go = (i: number, w: number): void => {
    if (w >= words.length || i === p.rest.length) return;
    const element = p.rest[i];
    if (isSlot(element)) {
      if (element.endsWith("...>")) {
        found.add(slotName(element));
        return;
      }
      for (let n = 1; w + n <= words.length; n++) {
        if (w + n === words.length) found.add(slotName(element));
        else go(i + 1, w + n);
      }
      return;
    }
    const optional = /^\[[^[\]]+\]$/.test(element);
    const choices = (optional ? element.slice(1, -1) : element).toLowerCase().split("|");
    if (w < words.length - 1 && choices.includes(words[w].toLowerCase())) go(i + 1, w + 1);
    if (optional) go(i + 1, w);
  };
  go(0, 0);
  return [...found];
}

/** `SlotKind` values that accept general objects during Tab completion. */
const THING_KINDS: ReadonlySet<string> = new Set(["thing", "things", "thing or words"]);

/**
 * Determines whether the trailing token of `typed` targets only `person`
 * (local players) and/or `player` (any connected player) slots across all
 * matching commands. Returns null if any matching slot accepts general things
 * (including `<this>` or untyped slots from older servers).
 */
export function namesWhom(
  commands: readonly OfferedCommand[],
  typed: string,
): { people: boolean; players: boolean } | null {
  let people = false;
  let players = false;
  for (const c of commands) {
    if (typeof c?.pattern !== "string") continue;
    for (const name of slotsAt(c.pattern, typed)) {
      const kind = name === "this" ? "thing" : (c.slots?.[name] ?? "thing");
      if (kind === "person") people = true;
      else if (kind === "player") players = true;
      else if (THING_KINDS.has(kind)) return null;
    }
  }
  return people || players ? { people, players } : null;
}

/** Command completion row displayed in the command popup. */
export interface Suggestion {
  pattern: string;
  /** Full command word (with `*` removed) inserted by Tab completion. */
  word: string;
  /** Remaining pattern text shown as an inline slot hint after Tab completion. */
  hint: string;
  /** Origin label ("you", "a feature", command set name, or object name(s)). */
  from: string;
  description: string;
  scope: CommandScope;
  objects: Ref[];
  /** Target object ID for `Name, <order>` rows (undefined for normal commands). */
  order?: ObjId;
}

/** Origin label shown in the popup for `Name, <text...>` order suggestions. */
export const AN_ORDER = "an order";

/**
 * Builds `Name, <text...>` order suggestions for in-reach objects with `orders`
 * enabled when `typed` is still on the first non-`@`, non-punctuation word.
 */
function orderRows(things: readonly ThingInReach[], typed: string): Suggestion[] {
  const t = splitWords(typed);
  if (!t.word || isMark(t.word) || t.word.startsWith("@") || t.rest.length > 0 || /\s$/.test(typed)) return [];
  const said = folded(t.word);
  return things.flatMap((thing): Suggestion[] => {
    const name = thing.orders ? namesOf(thing).find((n) => folded(n).startsWith(said)) : undefined;
    if (name === undefined) return [];
    const spoken = thing.where === "player";
    return [
      {
        pattern: `${name}, <text...>`,
        word: `${name},`,
        hint: "",
        from: AN_ORDER,
        description: spoken ? `Say something to ${thing.name}.` : `Give ${thing.name} an order.`,
        scope: thing.where === "held" ? "held" : "room",
        objects: [{ id: thing.id, name: thing.name }],
        order: thing.id,
      },
    ];
  });
}

/** Formats the display source label for a single offered command. */
function source(c: OfferedCommand): string {
  if (c.scope === "player") return "you";
  if (c.scope === "feature") return "a feature";
  return c.object.name;
}

/** Summarizes unique source names (e.g. "a lamp and 2 more"). */
function sources(names: string[]): string {
  const unique = [...new Set(names)];
  if (unique.length <= 2) return unique.join(" and ");
  return `${unique[0]} and ${unique.length - 1} more`;
}

/**
 * Returns deduplicated popup suggestions matching `typed` in server priority
 * order. When `meta` is true, filters to `@`-prefixed commands and omits order rows.
 */
export function suggestions(
  commands: readonly OfferedCommand[],
  typed: string,
  meta: boolean,
  things: readonly ThingInReach[] = [],
): Suggestion[] {
  return [...commandRows(commands, typed, meta), ...(meta ? [] : orderRows(things, typed))];
}

function commandRows(commands: readonly OfferedCommand[], typed: string, meta: boolean): Suggestion[] {
  const rows = new Map<string, { first: OfferedCommand; all: OfferedCommand[] }>();
  for (const c of commands) {
    if (typeof c?.pattern !== "string" || !c.pattern.trim()) continue;
    if (meta && !c.pattern.trimStart().startsWith("@")) continue;
    if (!fits(c.pattern, typed)) continue;
    const row = rows.get(c.pattern);
    if (row) row.all.push(c);
    else rows.set(c.pattern, { first: c, all: [c] });
  }
  return [...rows.values()].map(({ first, all }) => {
    const { restText } = splitWords(first.pattern);
    return {
      pattern: first.pattern,
      word: commandWord(first.pattern).word,
      hint: restText,
      from: sources(all.map(source)),
      description: all.find((c) => c.description)?.description ?? "",
      scope: first.scope,
      objects: all.map((c) => c.object),
    };
  });
}

/** Returns whether `word` exactly matches a non-order command word in `rows`. */
export function isCommandWord(rows: readonly Suggestion[], word: string): boolean {
  return rows.some((r) => r.order === undefined && r.word.toLowerCase() === word.toLowerCase());
}

/** Token of an active inline pattern hint, with `at` marking the currently active slot. */
export interface HintPart {
  text: string;
  at: boolean;
}

/**
 * Builds inline pattern hint tokens for `pattern` against `typed`, highlighting
 * active slots via `slotsAt`. Returns null once `typed` is empty or no longer fits.
 */
export function hintOf(pattern: string, typed: string): HintPart[] | null {
  if (!typed.trim() || !fits(pattern, typed) || !spells(pattern, splitWords(typed).word)) return null;
  const { rest } = splitWords(pattern);
  const here = new Set(slotsAt(pattern, typed));
  return [
    { text: commandWord(pattern).word, at: false },
    ...rest.map((element) => ({ text: element, at: isSlot(element) && here.has(slotName(element)) })),
  ];
}

// -- Named command lines (display object names, send `#id` to the server) --------------------------------------------

/**
 * Character range `[start, end)` in a command line representing a specific
 * object by name. Replaced with `#<id>` when sent (`lineSent`) as long as the
 * player does not edit those words, avoiding ambiguity with homonymous objects.
 */
export interface NameSpan {
  start: number;
  end: number;
  id: ObjId;
}

/** Command line text paired with object-bound `NameSpan` ranges. */
export interface NamedLine {
  text: string;
  names: readonly NameSpan[];
}

/** Wraps plain text as a `NamedLine` with no object spans. */
export const plainLine = (text: string): NamedLine => ({ text, names: [] });

/** Builds `<command> <words>` with `<words>` bound to object `id` (sent as `<command> #<id>`). */
export function objectLine(command: string, id: ObjId, words: string): NamedLine {
  const start = command.length + 1;
  return { text: `${command} ${words}`, names: [{ start, end: start + words.length, id }] };
}

/**
 * Object context-menu command (`thingCommands`): display label (`shown`),
 * command-line value (`line`), and optional caret offset for commands with
 * unfilled slots (`null` submits immediately).
 */
export interface ThingCommand {
  shown: string;
  line: NamedLine;
  caret: number | null;
}

/**
 * Returns deduplicated `<this>` commands defined on object `id`, formatted with
 * `words` bound as a `NameSpan` (sent as `#<id>`). Omits `[optional]` tokens,
 * picks the first `|` alternative, and sets `caret` to the first additional slot.
 */
export function thingCommands(commands: readonly OfferedCommand[], id: ObjId, words: string): ThingCommand[] {
  const found: ThingCommand[] = [];
  for (const c of commands) {
    if (c?.object?.id !== id || typeof c.pattern !== "string") continue;
    const { word, rest } = splitWords(c.pattern);
    if (!word || isSlot(word) || !rest.includes("<this>")) continue;
    const shown = [commandWord(c.pattern).word];
    let text = commandWord(c.pattern).word;
    const names: NameSpan[] = [];
    let caret: number | null = null;
    for (const element of rest) {
      if (/^\[[^[\]]+\]$/.test(element)) continue; // Omit optional literal tokens.
      text += " ";
      if (element === "<this>") {
        shown.push(words);
        names.push({ start: text.length, end: text.length + words.length, id });
        text += words;
      } else if (isSlot(element)) {
        shown.push(`<${slotName(element)}>`);
        caret ??= text.length;
      } else {
        const first = element.split("|")[0];
        shown.push(first);
        text += first;
      }
    }
    const command = { shown: shown.join(" "), line: { text, names }, caret };
    if (!found.some((f) => f.line.text === command.line.text)) found.push(command);
  }
  return found;
}

/** Returns whether `span` is bounded on both sides by whitespace or string boundaries. */
function standsAlone(text: string, { start, end }: NameSpan): boolean {
  if (!(0 <= start && start < end && end <= text.length)) return false;
  return (start === 0 || /\s/.test(text[start - 1])) && (end === text.length || /\s/.test(text[end]));
}

/** Returns spans in `line` still bounded by word boundaries (typing directly against a name detaches it). */
export function standing(line: NamedLine): NameSpan[] {
  return line.names.filter((span) => standsAlone(line.text, span));
}

/** Serializes `line` for the server, substituting each active `NameSpan` with `#<id>`. */
export function lineSent(line: NamedLine): string {
  let sent = line.text;
  for (const { start, end, id } of standing(line).sort((a, b) => b.start - a.start)) {
    sent = `${sent.slice(0, start)}#${id}${sent.slice(end)}`; // Replace right-to-left to preserve earlier offsets.
  }
  return sent;
}

/**
 * Remaps `names` after editing `before` to `after`. Shifts spans after the edit,
 * drops spans overlapped by the edit, and checks both prefix-first and suffix-first
 * diff interpretations so ambiguous insertions next to repeated characters preserve untouched spans.
 */
export function renamed(names: readonly NameSpan[], before: string, after: string): readonly NameSpan[] {
  if (names.length === 0 || before === after) return names;
  const most = Math.min(before.length, after.length);
  const same = (i: number, j: number) => before[i] === after[j];
  // Compute the changed range `[from, to)` from both prefix-first and suffix-first scans.
  let head = 0;
  while (head < most && same(head, head)) head++;
  let tail = 0;
  while (tail < most - head && same(before.length - 1 - tail, after.length - 1 - tail)) tail++;
  let back = 0;
  while (back < most && same(before.length - 1 - back, after.length - 1 - back)) back++;
  let front = 0;
  while (front < most - back && same(front, front)) front++;
  const readings = [
    [head, before.length - tail],
    [front, before.length - back],
  ];
  const shift = after.length - before.length;
  const kept: NameSpan[] = [];
  for (const span of names) {
    for (const [from, to] of readings) {
      if (to > span.start && from < span.end) continue; // Edit overlapped this span.
      const moved = to <= span.start ? { ...span, start: span.start + shift, end: span.end + shift } : span;
      if (after.slice(moved.start, moved.end) !== before.slice(span.start, span.end)) continue;
      kept.push(moved);
      break;
    }
  }
  return kept;
}

// -- In-reach object Tab completion ----------------------------------------------------------------------------------

/** Tab-completion candidate for an in-reach object: matched display `name` and inserted command `text`. */
export interface ThingMatch {
  thing: ThingInReach;
  name: string;
  text: string;
}

/** Maximum container nesting depth formatted as `item in holder in ...` by the server. */
const MAX_NESTING = 3;

/** Leading articles skipped during object matching, matching `moot.world.commands.ARTICLES`. */
export const ARTICLES: readonly string[] = ["a", "an", "the"];

/** Normalizes text for case- and whitespace-insensitive comparison. */
const folded = (text: string) => text.toLowerCase().split(/\s+/).filter(Boolean).join(" ");

/** Strips a leading article from folded text when followed by another word (e.g. `"a red ball"` -> `"red ball"`). */
function bare(text: string): string {
  const at = text.indexOf(" ");
  return at > 0 && ARTICLES.includes(text.slice(0, at)) ? text.slice(at + 1) : text;
}

/** Returns a thing's primary name followed by its aliases. */
const namesOf = (thing: ThingInReach) => [thing.name, ...thing.aliases];

/** Returns whether any object's bare name or alias starts with `bare(typed)`. */
const startsOne = (things: readonly ThingInReach[], typed: string) =>
  things.some((t) => namesOf(t).some((n) => bare(folded(n)).startsWith(bare(typed))));

/** Returns whether `words` prefix a contiguous run of words in `name` (mirrors server `_starts_a_run`). */
function startsARun(name: readonly string[], words: readonly string[]): boolean {
  for (let i = 0; i + words.length <= name.length; i++) {
    if (words.every((w, j) => name[i + j].startsWith(w))) return true;
  }
  return false;
}

/** Resolves `text` against `things` mirroring the server parser (`_named` / `_near_first`, exits as fallback). */
function namedBy(text: string, things: readonly ThingInReach[]): ThingInReach[] {
  const words = folded(text).split(" ");
  const named = (among: readonly ThingInReach[]) => {
    const names = among.map((t) => [t, namesOf(t).map((n) => folded(n).split(" "))] as const);
    const exact = names.filter(([, all]) => all.some((n) => n.join(" ") === words.join(" ")));
    return (exact.length > 0 ? exact : names.filter(([, all]) => all.some((n) => startsARun(n, words)))).map(
      ([t]) => t,
    );
  };
  const near = named(things.filter((t) => t.where !== "exit"));
  return near.length > 0 ? near : named(things.filter((t) => t.where === "exit"));
}

/** Strips a leading article from `name` when the shortened form still resolves to the exact same objects among `among`. */
function shortest(name: string, thing: ThingInReach, among: readonly ThingInReach[]): string {
  const short = bare(folded(name));
  if (short === folded(name)) return name;
  const whole = namedBy(name, among);
  const left = namedBy(short, among);
  const same = whole.length === left.length && whole.every((t) => left.includes(t));
  return same && whole.includes(thing) ? name.trim().replace(/^\S+\s+/, "") : name;
}

/** Formats completion text for `thing` using `shortest()`, appending ` in <holder>` chains for nested items. */
function fill(
  things: readonly ThingInReach[],
  byId: ReadonlyMap<ObjId, ThingInReach>,
  thing: ThingInReach,
  name: string,
): string {
  const near = things.filter((t) => t.where !== "inside" && t.where !== "carried");
  const among = (t: ThingInReach) =>
    t.where === "inside" ? things.filter((s) => s.where === "inside" && s.in === t.in) : near;
  let out = shortest(name, thing, among(thing));
  let at: ThingInReach | undefined = thing;
  for (let step = 0; at?.where === "inside" && at.in !== undefined && step < MAX_NESTING; step++) {
    at = byId.get(at.in);
    if (!at) return out;
    out += ` in ${shortest(at.name, at, among(at))}`;
  }
  return out;
}

/**
 * Matches `phrase` against `things` (case- and leading-article-insensitive),
 * returning prefix matches first and substring matches second in server order.
 * Bare articles (e.g. `"an"`) match only prefixes past the article, not substrings.
 */
export function matchThings(things: readonly ThingInReach[], phrase: string): ThingMatch[] {
  const typed = bare(folded(phrase));
  const found: ThingMatch[] = [];
  const seen = new Set<ThingInReach>();
  const byId = new Map(things.map((t) => [t.id, t] as const));
  const tiers = [(n: string) => n.startsWith(typed)];
  if (!ARTICLES.includes(typed)) tiers.push((n: string) => n.includes(typed));
  for (const fits of tiers) {
    for (const thing of things) {
      if (seen.has(thing)) continue;
      const name = namesOf(thing).find((n) => fits(bare(folded(n))));
      if (name === undefined) continue;
      seen.add(thing);
      found.push({ thing, name, text: fill(things, byId, thing, name) });
    }
  }
  return found;
}

/** English ordinal words recognized by the server disambiguation parser (`ORDINALS`). */
const ORDINALS = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"];
/** Reserved parser keywords/pronouns that cannot unambiguously answer a disambiguation prompt by name. */
const READ_OTHERWISE = new Set([
  ...["again", "g", "oops", "me", "here", "my", "all"],
  ...["it", "them", "him", "her", "his", "their"],
]);

/**
 * Picks the disambiguation answer sent when tapping `choice`: uses the trimmed
 * name if unambiguous among `choices` and not colliding with ordinals, pronouns,
 * command words, or apostrophes; otherwise falls back to `#<id>`.
 */
export function choiceAnswer(
  choice: Ref,
  choices: readonly Ref[],
  commands: readonly OfferedCommand[] = [],
  things: readonly ThingInReach[] = [],
): string {
  const number = `#${choice.id}`;
  const words = folded(choice.name);
  const phrase = bare(words);
  const first = words.split(" ")[0];
  if (!/^\p{L}/u.test(words) || /^\d+(st|nd|rd|th)?$/.test(phrase) || ORDINALS.includes(phrase)) return number;
  if (READ_OTHERWISE.has(first) || READ_OTHERWISE.has(phrase.split(" ")[0]) || /['’]/.test(words)) return number;
  if (commands.some((c) => typeof c?.pattern === "string" && spells(c.pattern, first))) return number;
  const aliases = (id: ObjId) => things.find((t) => t.id === id)?.aliases ?? [];
  const same = (c: Ref) => [c.name, ...aliases(c.id)].some((n) => folded(n) === words || bare(folded(n)) === phrase);
  return choices.some((c) => c.id !== choice.id && same(c)) ? number : choice.name.trim();
}

/** Moves the current player's own match to the end of `matches` while preserving relative order. */
export function selfLastOf(matches: readonly ThingMatch[], player?: ObjId): ThingMatch[] {
  const me = (m: ThingMatch) => m.thing.id === player && m.thing.where === "player";
  return [...matches.filter((m) => !me(m)), ...matches.filter(me)];
}

/** Formats the location label shown beside an object in Tab completion ("you", "player", "in <holder>", or `where`). */
export function whereLabel(thing: ThingInReach, player?: ObjId, things: readonly ThingInReach[] = []): string {
  if (thing.where === "player") return thing.id === player ? "you" : "player";
  if (thing.where === "inside") {
    const holder = things.find((t) => t.id === thing.in);
    return holder ? `in ${holder.name}` : "inside";
  }
  return thing.where;
}

/** Builds the candidate pool for `person`/`player` slots (local players first, then other connected players). */
function peopleAndPlayers(
  near: readonly ThingInReach[],
  players: readonly ThingInReach[],
  whom: { people: boolean; players: boolean },
): ThingInReach[] {
  const people = whom.people ? near.filter((t) => t.where === "player") : [];
  const here = new Set(people.map((t) => t.id));
  return [...people, ...(whom.players ? players.filter((p) => !here.has(p.id)) : [])];
}

/** Range `[start, end)` in the command line eligible for object Tab completion, with ranked `matches`. */
export interface ThingSpan {
  start: number;
  end: number;
  matches: ThingMatch[];
}

/** Curly apostrophe typed by mobile keyboards, normalized to straight `'` like the server parser. */
const CURLY = "’";

/** Extracts the owner name from a possessive word (`Bob's` -> `Bob`, `James'` -> `James`), or returns null. */
export function possessive(word: string): string | null {
  const straight = word.split(CURLY).join("'");
  if (straight.length > 2 && straight.endsWith("'s")) return straight.slice(0, -2);
  if (straight.length > 2 && straight.endsWith("s'")) return straight.slice(0, -1);
  return null;
}

/** Strips a leading article from a carried object's name after a possessive (e.g. `Bob's hat`). */
const unarticled = (name: string) => name.replace(/^(a|an|the)\s+(?=\S)/i, "");

/** Resolves possessive pronouns (`his`/`her`/`their`) to the player ID tracked by `possessives`. */
function pronounPossessor(possessives: Possessives, word: string): ObjId | undefined {
  const said = PRONOUN_POSSESSIVES.find((p) => p === word.toLowerCase());
  return said === undefined ? undefined : possessives[said];
}

/**
 * Matches items carried by another player after a possessive (`Bob's h`, `his h`)
 * in `before.slice(from)`, returning a `ThingSpan` with unarticled completion text,
 * or null if no possessive or matching carried item applies.
 */
function possessed(
  things: readonly ThingInReach[],
  before: string,
  from: number,
  end: number,
  possessives: Possessives,
): ThingSpan | null {
  const words = [...before.slice(from).matchAll(/\S+/g)].map((m) => ({ start: from + m.index, text: m[0] }));
  const caretWord = /\s$/.test(before) ? words.length : words.length - 1;
  const at = words
    .slice(0, caretWord)
    .findLastIndex((w) => possessive(w.text) !== null || pronounPossessor(possessives, w.text) !== undefined);
  if (at < 0) return null;
  const byName = () => {
    const people = things.filter((t) => t.where === "player");
    const name = (i: number) => [...words.slice(i, at).map((w) => w.text), possessive(words[at].text)].join(" ");
    const named = (phrase: string) => matchThings(people, phrase.split(CURLY).join("'"));
    const first = [...Array(at + 1).keys()].find((i) => startsOne(people, folded(name(i).split(CURLY).join("'"))));
    return named(name(first ?? at)).map((m) => m.thing.id);
  };
  const pronoun = pronounPossessor(possessives, words[at].text);
  const whose = new Set(pronoun !== undefined ? [pronoun] : byName());
  const carried = things.filter((t) => t.where === "carried" && t.in !== undefined && whose.has(t.in));
  const rest = words[at + 1];
  const start = rest === undefined ? before.length : rest.start;
  const matches = matchThings(carried, before.slice(start)).map((m) => ({ ...m, text: unarticled(m.name) }));
  return matches.length > 0 ? { start, end, matches } : null;
}

/**
 * Finds the object Tab-completion span at `caret` in `line`, or null if on the
 * command word or no candidate matches. Handles multi-word object prefixes,
 * possessive carried-item lookup (`possessed`), and person/player slot filtering (`namesWhom`).
 */
export function thingSpan(
  things: readonly ThingInReach[],
  line: string,
  caret: number,
  commands: readonly OfferedCommand[] = [],
  possessives: Possessives = {},
  players: readonly ThingInReach[] = [],
): ThingSpan | null {
  if (things.length === 0 && players.length === 0) return null;
  const before = line.slice(0, caret);
  const { word } = splitWords(before);
  if (!word) return null;
  const from = before.length - before.replace(/^\s+/, "").length + word.length; // Offset immediately after command word.
  if (!isMark(word) && !/\s/.test(before[from] ?? "")) return null; // Still editing the command word.
  const end = caret + (/^\S*/.exec(line.slice(caret))?.[0].length ?? 0);
  const owned = possessed(things, before, from, end, possessives);
  if (owned) return owned;
  const near = things.filter((t) => t.where !== "carried");
  const whom = namesWhom(commands, before);
  const pool = whom === null ? near : peopleAndPlayers(near, players, whom);
  if (pool.length === 0) return null;
  const starts: number[] = [];
  if (before.length === from || /\s$/.test(before)) starts.push(caret);
  else {
    for (let i = from; i < before.length; i++) {
      if (/\S/.test(before[i]) && (i === from || /\s/.test(before[i - 1]))) starts.push(i);
    }
  }
  const at = starts.find((s) => startsOne(pool, folded(before.slice(s))));
  if (at !== undefined) return { start: at, end, matches: matchThings(pool, before.slice(at)) };
  for (const s of starts) {
    const matches = matchThings(pool, before.slice(s));
    if (matches.length > 0) return { start: s, end, matches };
  }
  return null;
}

// -- Multi-line compose handoff for long `@send` / `@reply` commands -------------------------------------------------

/** Commands eligible to open the multi-line compose box when input exceeds the single-line limit. */
export const MESSAGE_WORDS: readonly string[] = ["@send", "@reply"];

/**
 * Splits a `@send <recipient> <text...>` or `@reply <text...>` line into the
 * command that opens the compose box and the draft message body, matching
 * multi-word player names from `known` first. Returns null if not a message
 * command or if no message body follows.
 */
export function messageParts(line: string, known: readonly ThingInReach[]): { command: string; text: string } | null {
  const words = [...line.matchAll(/\S+/g)];
  const word = words[0]?.[0].toLowerCase();
  if (word === undefined || !MESSAGE_WORDS.includes(word)) return null;
  let take = 0; // Number of recipient words after the command (0 for `@reply`).
  if (word === "@send") {
    const names = new Set(known.map((k) => folded(k.name)));
    take = 1;
    for (let k = words.length - 2; k > 1; k--) {
      if (
        names.has(
          folded(
            words
              .slice(1, 1 + k)
              .map((w) => w[0])
              .join(" "),
          ),
        )
      ) {
        take = k;
        break;
      }
    }
  }
  const last = words[take];
  if (words.length < take + 2 || last?.index === undefined) return null;
  const text = line.slice(last.index + last[0].length).trim();
  const command = [word, ...words.slice(1, 1 + take).map((w) => w[0])].join(" ");
  return text ? { command, text } : null;
}
