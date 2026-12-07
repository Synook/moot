// WebSocket world-event types and inbound message parser.

import { isRecord, list, objectId, toRef, toVia, whole } from "./format";
import { cardPart, inboxCard, lettersCard, type InboxCard, type LettersCard } from "./messages";
import {
  PART_KINDS,
  partText,
  playerStatus,
  type Allowance,
  type NamePart,
  type ObjId,
  type Part,
  type PlayerStatus,
  type Quota,
  type Ref,
  type Via,
} from "./types";

/** Verb location for an error traceback link in the console. */
export interface SourceLink {
  object: ObjId;
  verb: string;
  line?: number;
}

/** Room exit direction and optional exit object ID (null for virtual exits or older servers). */
export interface Exit {
  direction: string;
  id: ObjId | null;
}

/**
 * Legacy room payload (core 25 and earlier). Core 26+ sends `CardEvent` instead.
 * May represent any looked-at room; current player location comes from `LocationEvent`.
 */
export interface Room {
  id: ObjId | null;
  name: string;
  description: string;
  exits: Exit[];
  contents: Ref[];
  players: RoomPlayer[];
}

export interface RoomPlayer extends Ref {
  status?: PlayerStatus;
}

/**
 * Authoritative current player location (`LocationEvent`).
 * Drives the exit bar, current-room highlighting, and in-reach resolution.
 */
export interface Location {
  id: ObjId | null;
  name: string;
  exits: Exit[];
  players: RoomPlayer[];
}

/** Structured `@examine` card payload. */
export interface Examined {
  id: ObjId;
  name: string;
  parent: Ref | null;
  owner: Ref | null;
  location: Ref | null;
  /** Source and destination rooms for exits; null for non-exits or older servers. */
  leads: { from: Ref | null; to: Ref | null } | null;
  description: string;
  fertile: boolean;
  commands: string[];
  /** Display pronouns for players (e.g. "she/her"); null for non-players or older servers. */
  pronouns: string | null;
}

/**
 * Interactive prompt from `ask()` or `which()`, answered by the player's next command line.
 * `from` and `owner` identify the prompting object and verb owner when provided by the server.
 */
export interface Prompt {
  text: string;
  task: string;
  from: Ref | null;
  owner: Ref | null;
  choices?: Choice[];
}

/**
 * Disambiguation choice offered by the parser or `which()`.
 * Rendered as clickable buttons in the console; only accepted on server `error` and `prompt` events.
 */
export type Choice = Ref;

/** Reason an interactive prompt ended. */
export type PromptEnd = "answered" | "aborted" | "timeout" | "killed";
const PROMPT_ENDS: readonly string[] = ["answered", "aborted", "timeout", "killed"];

export type WorldEvent =
  | TextEvent
  | { type: "system"; text: string }
  | ErrorEvent
  | CardEvent
  | RoomEvent
  | { type: "examine"; examine: Examined }
  | { type: "prompt"; prompt: Prompt }
  | { type: "prompt_end"; task: string; reason: PromptEnd }
  | { type: "motd"; text: string }
  | { type: "accept_terms"; text: string }
  | QuotaEvent
  | LocationEvent
  | ChangedEvent
  | ReportsEvent
  | InboxEvent
  | InboxCardEvent
  | LettersEvent
  | ComposeEvent
  | Resumed;

/** Server-generated `@inbox` card event (`kind: "inbox"`). `text` provides plain-text copy fallback. */
export interface InboxCardEvent {
  type: "inbox-card";
  text: string;
  card: InboxCard;
}

/** Server-generated `@read` card event (`kind: "letters"`). `text` provides plain-text copy fallback. */
export interface LettersEvent {
  type: "letters";
  text: string;
  card: LettersCard;
}

/** Server-generated compose trigger (`kind: "compose"`) that opens the message composer for `to`. */
export interface ComposeEvent {
  type: "compose";
  to: NamePart;
}

/**
 * Room card emitted by core 26+ `look` (`kind: "room"`, restricted to wizard verbs).
 * The first line is the room's own `NamePart`, followed by description, contents, and players.
 */
export interface CardEvent {
  type: "card";
  room: ObjId;
  text: string;
  parts: Part[];
  run?: number;
  via?: Via;
}

/** Legacy room card event (core 25 and earlier); superseded by `CardEvent`. */
export interface RoomEvent {
  type: "room";
  room: Room;
  via?: Via;
}

/**
 * Task failure or parser error event.
 * Carries optional verb `source` (tracebacks), `via` (third-party `fail()` attribution),
 * disambiguation `choices`, and rich text `parts`.
 */
export interface ErrorEvent {
  type: "error";
  text: string;
  source?: SourceLink;
  choices?: Choice[];
  via?: Via;
  parts?: Part[];
}

/**
 * Standard console output event from `tell()` or server messages.
 * Consecutive events sharing `run` and `via` are grouped into one transcript block.
 * `parts` carries server-verified object references for interactive name chips and links.
 */
export interface TextEvent {
  type: "text";
  text: string;
  run?: number;
  via?: Via;
  parts?: Part[];
}

/** Pushed to connected admins/wizards whenever the open moderation report count changes. */
export interface ReportsEvent {
  type: "reports";
  open: number;
}

/** Pushed by the server whenever the player's unread direct-message count changes. */
export interface InboxEvent {
  type: "inbox";
  unread: number;
}

/** Pushed by the server on connect, movement, or room exit changes to sync current location state. */
export interface LocationEvent {
  type: "location";
  location: Location;
}

/** Pushed after a task mutates an object so the Objects pane can refresh it if currently open. */
export interface ChangedEvent {
  type: "changed";
  id: ObjId;
}

/** Pushed after a task changes a player's object, task, or schedule quota usage. */
export interface QuotaEvent {
  type: "quota";
  quota: Quota;
}

/**
 * Sent first when a reconnect resumes an active presence grace period instead of starting fresh.
 * Precedes `missed` buffered events (`dropped` older events were discarded); `away` is client-measured ms.
 */
export interface Resumed {
  type: "resumed";
  missed: number;
  dropped: number;
  /** Client-measured outage duration in milliseconds (omitted on a tab's first connection). */
  away?: number;
}

/** Commands still accepted by the server while waiting for updated terms acceptance. */
export const UNGATED_WORDS: readonly string[] = ["@quit", "@abort", "help"];

/** Returns true if `line` starts with a command allowed before accepting updated terms. */
export function ungated(line: string): boolean {
  const word = line.trim().split(/\s+/)[0]?.toLowerCase() ?? "";
  return UNGATED_WORDS.includes(word);
}

export interface CommandMessage {
  type: "command";
  line: string;
}

/** Parses and validates a raw WebSocket payload into a `WorldEvent`, or null if malformed/suppressed. */
export function parseEvent(raw: unknown): WorldEvent | null {
  let data: unknown;
  try {
    data = typeof raw === "string" ? JSON.parse(raw) : raw;
  } catch {
    return null;
  }
  if (isRecord(data) && data.type === "resumed") {
    return { type: "resumed", missed: count(data.missed), dropped: count(data.dropped) };
  }
  if (isRecord(data) && data.type === "room") return parseRoom(data);
  if (isRecord(data) && data.type === "examine") return parseExamine(data);
  if (isRecord(data) && data.type === "prompt") return parsePrompt(data);
  if (isRecord(data) && data.type === "quota") return parseQuota(data);
  if (isRecord(data) && data.type === "location") return parseLocation(data);
  if (isRecord(data) && data.type === "changed") {
    const id = objectId(data.id);
    return id === null ? null : { type: "changed", id };
  }
  if (isRecord(data) && data.type === "reports") {
    const open = data.open;
    return typeof open === "number" && Number.isInteger(open) && open >= 0 ? { type: "reports", open } : null;
  }
  if (isRecord(data) && data.type === "inbox") {
    const unread = whole(data.unread);
    return unread === null ? null : { type: "inbox", unread };
  }
  if (isRecord(data) && data.type === "prompt_end") {
    const task = taskId(data.task);
    if (task === null) return null;
    const reason = PROMPT_ENDS.includes(data.reason as string) ? (data.reason as PromptEnd) : "answered";
    return { type: "prompt_end", task, reason };
  }
  if (!isRecord(data) || typeof data.text !== "string") return null;
  if (data.type === "system" && data.kind === "motd") return { type: "motd", text: data.text };
  if (data.type === "system" && data.kind === "accept_terms") return { type: "accept_terms", text: data.text };
  // Core 26+ emits `kind: "room"` as a single rich-text card whose first line is the room NamePart.
  // Suppress legacy plain `kind: "room"` lines (core 25, followed by a `room` event) and `kind: "examine"`
  // lines (followed by an `examine` event).
  if (data.type === "text" && data.kind === "room") {
    const shown = partsOf(data.parts, data.text, true);
    const room = shown ? cardRoom(shown) : null;
    if (room === null) return null;
    const run = runId(data.run);
    const via = toVia(data.via);
    const tags = { ...(run === null ? {} : { run }), ...(via ? { via } : {}) };
    return { type: "card", room, text: data.text, parts: shown!, ...tags };
  }
  if (data.type === "text" && data.kind === "examine") return null;
  // Server-only inbox/message cards fall back to plain text if their structured payload fails validation.
  const card = isRecord(data.card) ? data.card : null;
  if (data.type === "text" && data.kind === "inbox" && card) {
    const inbox = inboxCard(card);
    if (inbox) return { type: "inbox-card", text: data.text, card: inbox };
  }
  if (data.type === "text" && data.kind === "letters" && card) {
    const letters = lettersCard(card);
    if (letters) return { type: "letters", text: data.text, card: letters };
  }
  if (data.type === "text" && data.kind === "compose" && card) {
    const to = cardPart(card.to);
    if (to) return { type: "compose", to };
  }
  const parts = data.type === "text" || data.type === "error" ? partsOf(data.parts, data.text) : null;
  const withParts = parts ? { parts } : {};
  if (data.type === "error") {
    const via = toVia(data.via);
    const error: ErrorEvent = { type: "error", text: data.text, ...(via ? { via } : {}), ...withParts };
    const choices = choicesOf(data.choices);
    if (choices) return { ...error, choices };
    // Error traceback events attach object/verb and optional 1-based line (null if verb never executed).
    const object = objectId(data.object);
    const { verb, line } = data;
    if (object === null || typeof verb !== "string" || !verb) return error;
    const source: SourceLink = { object, verb };
    if (typeof line === "number" && line >= 1) source.line = Math.floor(line);
    return { ...error, source };
  }
  // Only `text` events carry `run` and `via`; unknown event types fall back to plain text without them.
  const run = data.type === "text" ? runId(data.run) : null;
  if (run !== null) {
    const via = toVia(data.via);
    return { type: "text", text: data.text, run, ...(via ? { via } : {}), ...withParts };
  }
  if (data.type === "text") return { type: "text", text: data.text, ...withParts };
  return { type: data.type === "system" ? "system" : "text", text: data.text };
}

/**
 * Validates rich-text `parts` against plain `text`. Returns null (falling back to plain text)
 * if any entry is invalid, no object parts exist, or joined text does not match `text` exactly.
 * When `card` is true (room cards), preserves player `status` and thing `owner` on non-link parts.
 */
function partsOf(value: unknown, text: string, card = false): Part[] | null {
  if (!Array.isArray(value)) return null;
  const parts: Part[] = [];
  for (const item of value) {
    if (typeof item === "string") {
      if (item) parts.push(item);
      continue;
    }
    if (!isRecord(item)) return null;
    const id = objectId(item.id);
    const { name, words } = item;
    const kind = PART_KINDS.find((k) => k === item.kind);
    if (id === null || typeof name !== "string" || !kind) return null;
    if (words !== undefined && words !== null && typeof words !== "string") return null;
    const part: NamePart = typeof words === "string" ? { id, name, kind, words } : { id, name, kind };
    if (!partText(part)) return null; // Reject empty labels that cannot be rendered or clicked.
    const status = card && kind === "player" && part.words === undefined ? playerStatus(item.status) : undefined;
    const owner = card && kind === "thing" && part.words === undefined ? toRef(item.owner) : null;
    parts.push(status ? { ...part, status } : owner ? { ...part, owner } : part);
  }
  if (!parts.some((p) => typeof p !== "string")) return null;
  return parts.map(partText).join("") === text ? parts : null;
}

/**
 * Extracts the room ID from a core 26+ room card when the first line is a standalone room `NamePart`
 * (not a custom-word link). Returns null otherwise so legacy core 25 plain room lines are skipped.
 */
export function cardRoom(parts: readonly Part[]): ObjId | null {
  const [first, next] = parts;
  if (typeof first === "string" || first === undefined || first.kind !== "room" || first.words !== undefined) {
    return null;
  }
  return next === undefined || (typeof next === "string" && next.startsWith("\n")) ? first.id : null;
}

/** Validates a legacy `room` event, dropping malformed entries and requiring a string `name`. */
function parseRoom(data: Record<string, unknown>): WorldEvent | null {
  if (typeof data.name !== "string") return null;
  const refs = (value: unknown): Ref[] => list(value).flatMap((r) => toRef(r) ?? []);
  const room: Room = {
    id: objectId(data.id),
    name: data.name,
    description: typeof data.description === "string" ? data.description : "",
    exits: exitList(data.exits),
    contents: refs(data.contents),
    players: roomPlayers(data.players),
  };
  const via = toVia(data.via);
  return via ? { type: "room", room, via } : { type: "room", room };
}

function roomPlayers(value: unknown): RoomPlayer[] {
  return list(value).flatMap((p) => {
    const ref = toRef(p);
    if (!ref) return [];
    const status = isRecord(p) ? playerStatus(p.status) : undefined;
    return [status ? { ...ref, status } : ref];
  });
}

function exitList(value: unknown): Exit[] {
  return list(value).flatMap((e) =>
    isRecord(e) && typeof e.direction === "string" && e.direction.trim()
      ? [{ direction: e.direction.trim(), id: objectId(e.id) }]
      : [],
  );
}

function parseLocation(data: Record<string, unknown>): WorldEvent | null {
  const location: Location = {
    id: objectId(data.id),
    name: typeof data.name === "string" ? data.name : "",
    exits: exitList(data.exits),
    players: roomPlayers(data.players),
  };
  return { type: "location", location };
}

function parseExamine(data: Record<string, unknown>): WorldEvent | null {
  const id = objectId(data.id);
  if (id === null || typeof data.name !== "string") return null;
  const examine: Examined = {
    id,
    name: data.name,
    parent: toRef(data.parent),
    owner: toRef(data.owner),
    location: toRef(data.location),
    leads: isRecord(data.leads) ? { from: toRef(data.leads.from), to: toRef(data.leads.to) } : null,
    description: typeof data.description === "string" ? data.description : "",
    fertile: data.fertile === true,
    commands: list(data.commands).filter((c): c is string => typeof c === "string" && c.trim() !== ""),
    pronouns: typeof data.pronouns === "string" && data.pronouns.trim() ? data.pronouns : null,
  };
  return { type: "examine", examine };
}

function parsePrompt(data: Record<string, unknown>): WorldEvent | null {
  const task = taskId(data.task);
  if (task === null || typeof data.text !== "string") return null;
  const prompt: Prompt = { text: data.text, task, from: toRef(data.from), owner: toRef(data.owner) };
  const choices = choicesOf(data.choices);
  return { type: "prompt", prompt: choices ? { ...prompt, choices } : prompt };
}

/** Validates disambiguation choices: requires at least 2 unique, non-empty object refs. */
function choicesOf(value: unknown): Choice[] | null {
  if (!Array.isArray(value) || value.length < 2) return null;
  const choices: Choice[] = [];
  for (const item of value) {
    const choice = toRef(item);
    if (choice === null || !choice.name.trim() || choices.some((c) => c.id === choice.id)) return null;
    choices.push(choice);
  }
  return choices;
}

function parseQuota(data: Record<string, unknown>): WorldEvent | null {
  const sent = isRecord(data.quota) ? data.quota : {};
  const objects = allowance(sent.objects);
  const tasks = allowance(sent.tasks);
  if (!objects || !tasks) return null;
  const schedules = allowance(sent.schedules);
  return { type: "quota", quota: schedules ? { objects, tasks, schedules } : { objects, tasks } };
}

function allowance(value: unknown): Allowance | null {
  if (!isRecord(value)) return null;
  const whole = (n: unknown): n is number => typeof n === "number" && Number.isInteger(n) && n >= 0;
  const { used, limit } = value;
  if (!whole(used) || (limit !== null && !whole(limit))) return null;
  return { used, limit };
}

function taskId(value: unknown): string | null {
  if (typeof value === "string" && value) return value;
  return typeof value === "number" && Number.isFinite(value) ? String(value) : null;
}

const runId = (value: unknown): number | null =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;

const count = (value: unknown): number =>
  typeof value === "number" && Number.isInteger(value) && value > 0 ? value : 0;

