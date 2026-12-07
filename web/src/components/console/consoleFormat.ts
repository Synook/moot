// Console transcript types, constants, and pure formatting helpers.

import type { MouseEvent } from "react";
import type { NamedLine } from "../../commands";
import {
  englishList,
  type Builtin,
  type Choice,
  type Examined,
  type Exit,
  type InboxCard,
  type LettersCard,
  type Location,
  type NamePart,
  type ObjId,
  type OfferedCommand,
  type Part,
  type Prompt,
  type Ref,
  type Room,
  type RoomPlayer,
  type SourceLink,
  type ThingInReach,
  type Via,
} from "../../moot";
import type { NameMenuItem, NameMenuParts } from "../objects/Parts";
import type { FocusCause } from "./CommandLine";

/**
 * Plain transcript line kinds: world output (`text`), errors, client notices (`system`),
 * echoed commands (`echo`), `;` eval input (`eval`), eval output (`result`), and reconnect markers (`marker`).
 */
export type TextKind = "text" | "error" | "system" | "echo" | "eval" | "result" | "marker";
export type LineKind = TextKind | "card" | "room" | "examine" | "answer" | "motd" | "inbox" | "letters";

/** Prefix used by the server on Python eval result lines. */
export const RESULT = "=> ";

export const NONE: readonly Builtin[] = [];
export const NONE_OFFERED: readonly OfferedCommand[] = [];
export const NONE_IN_REACH: readonly ThingInReach[] = [];

/** Inline recovery action appended to a disconnect or takeover notice. */
export type Offer = "reconnect" | "useHere";

/**
 * Player's current room state paired with transcript line IDs: `since` is the next line ID when
 * entering this room, and `at` is the next line ID when the latest location update arrived.
 */
export interface Here {
  location: Location;
  since: number;
  at: number;
}

/**
 * Return the line ID of the most recent card for the player's current room shown since arrival
 * (either a core 26+ `card` or legacy `room` event), or undefined if none applies.
 */
export function liveCard(lines: readonly Line[], here: Here | null | undefined): number | undefined {
  const id = here?.location.id;
  if (id === null || id === undefined) return undefined;
  return lines.findLast((line) => line.id >= here!.since && cardOf(line) === id)?.id;
}

/** Extract the room ID from a `card` or legacy `room` line, or undefined for other line kinds. */
function cardOf(line: Line): ObjId | null | undefined {
  return line.kind === "card" ? line.room : line.kind === "room" ? line.room.id : undefined;
}

/**
 * Transcript entry union. World text lines may carry server-assigned `run` IDs, `via` author
 * attributions, interactive `choices`, and structured `parts` for object names and links.
 */
export type Line =
  | {
      id: number;
      kind: TextKind;
      text: string;
      source?: SourceLink;
      offer?: Offer;
      run?: number;
      via?: Via;
      choices?: Choice[];
      parts?: Part[];
    }
  | CardLine
  | { id: number; kind: "room"; room: Room; via?: Via }
  | { id: number; kind: "examine"; examine: Examined }
  | { id: number; kind: "answer"; text: string; question: string }
  | { id: number; kind: "motd"; text: string }
  | { id: number; kind: "inbox"; text: string; card: InboxCard }
  | { id: number; kind: "letters"; text: string; card: LettersCard };

/** Room card rendered from a structured `look` text event (`CardEvent`), with the heading on the first line. */
export interface CardLine {
  id: number;
  kind: "card";
  room: ObjId;
  text: string;
  parts: Part[];
  via?: Via;
}

/** Imperative handle exposed by `Console` to the workspace (running commands, composing messages, focusing, and name menus). */
export interface ConsoleHandle {
  run(line: string | NamedLine, cause?: FocusCause): void;
  compose(to: NamePart): void;
  focus(cause: FocusCause): void;
  menuOf(part: NamePart): NameMenuParts;
  choose(item: NameMenuItem, e: MouseEvent<HTMLElement>): void;
}

/** Command line placeholder while a question prompt is awaiting an answer. */
export const ANSWER_PLACEHOLDER = "Your answer, or @abort";
/** Command line placeholder while the terms gate is active. */
export const GATE_PLACEHOLDER = "@quit, @abort or help, until you accept the terms";
/** Terms-gate status messages before and after a blocked command attempt. */
export const GATE_HINT = "Until you accept them, the command line sends only @quit, @abort and help.";
export const GATE_REFUSED = "Not sent. Until you accept the terms, the command line sends only @quit, @abort and help.";

/** Name-menu notices shown when commands are blocked by an active prompt or terms gate. */
export const MENU_ANSWER_FIRST = "Answer the question first.";
/** Player name-menu action labels. */
export const SEND_MESSAGE = "Send a message";
export const GAG = "Gag";
/** Message-menu action labels and header formatter. */
export const REPLY = "Reply";
export const DELETE = "Delete";
export const REPORT = "Report";
export const messageHead = (number: number) => `Message ${number}`;
export const MENU_ACCEPT_FIRST = "Accept the terms first.";

/**
 * Format a reconnect marker showing how long the client was disconnected (`ms`),
 * noting if the server dropped buffered lines (`dropped`).
 */
export function awayLabel(ms: number, dropped = 0): string {
  const seconds = Math.max(1, Math.round(ms / 1000));
  const minutes = Math.round(seconds / 60);
  const span =
    seconds < 60 ? `${seconds} second${seconds === 1 ? "" : "s"}` : `${minutes} minute${minutes === 1 ? "" : "s"}`;
  return `Away for ${span}.${dropped > 0 ? " Some lines were lost." : ""}`;
}

/**
 * Merge `line` into `last` when both are consecutive world `text` lines from the same server `run`
 * and with the same `via` attribution; otherwise return null so `line` starts a new block.
 * Grouping by server-controlled `run` and `via` prevents a verb's output from spoofing standalone
 * messages from other tasks or disguising third-party code attribution. Lines without a `run` never merge.
 */
export function continuesBlock(last: Line | undefined, line: Line): Line | null {
  if (line.kind !== "text" || line.run === undefined) return null;
  if (last?.kind !== "text" || last.run !== line.run || !sameVia(last.via, line.via)) return null;
  const joined = { ...last, text: `${last.text}\n${line.text}` };
  if (!last.parts && !line.parts) return joined;
  return { ...joined, parts: [...(last.parts ?? [last.text]), "\n", ...(line.parts ?? [line.text])] };
}

/** Return true if two `via` attribution lists contain the same player IDs in the same order. */
function sameVia(a: readonly Ref[] | undefined, b: readonly Ref[] | undefined): boolean {
  return (a ?? []).map((r) => r.id).join(" ") === (b ?? []).map((r) => r.id).join(" ");
}

/** Maximum author names displayed inline before collapsing extras into "and N more". */
export const VIA_NAMES = 3;

/**
 * Format `via` author names (nearest first). Truncates after `VIA_NAMES` unless `all` is true
 * (used for tooltips and screen readers).
 */
export function viaLabel(via: readonly Ref[], all = false): string {
  const names = via.map((r) => r.name);
  if (all || names.length <= VIA_NAMES) return `via ${names.join(", ")}`;
  const shown = names.slice(0, VIA_NAMES - 1);
  return `via ${shown.join(", ")} and ${names.length - shown.length} more`;
}

/** Build the `data-via` attribute that reserves trailing line space for a `ViaTag`. */
export function viaRoom(via: Via | undefined): { "data-via"?: string } {
  return via ? { "data-via": viaLabel(via) } : {};
}

/** Format a clickable traceback link label (e.g. "Open #6.fumble at line 4"). */
export function sourceLabel({ object, verb, line }: SourceLink): string {
  return `Open #${object}.${verb}${line ? ` at line ${line}` : ""}`;
}

/**
 * Format the prompt attribution line (e.g. "a sphinx (#12, Alice's) asks:" or "The world asks:").
 * Returns null for prompts from the player's own verbs or installed command sets.
 */
export function askerLabel(
  prompt: Pick<Prompt, "from" | "owner">,
  player?: ObjId,
  sets: readonly ObjId[] = [],
): string | null {
  const { from, owner } = prompt;
  if (!from || from.id === player || sets.includes(from.id)) return null;
  if (from.id === 0) return "The world asks:";
  const whose = owner ? `, ${owner.id === player ? "yours" : `${owner.name}'s`}` : "";
  return `${from.name} (#${from.id}${whose}) asks:`;
}

/** Canonical exit direction order (compass clockwise, then vertical and in/out) with abbreviations. */
const DIRECTIONS: readonly (readonly string[])[] = [
  ["north", "n"],
  ["northeast", "ne"],
  ["east", "e"],
  ["southeast", "se"],
  ["south", "s"],
  ["southwest", "sw"],
  ["west", "w"],
  ["northwest", "nw"],
  ["up", "u"],
  ["down", "d"],
  ["in"],
  ["out"],
];

/**
 * Sort room exits deterministically: canonical directions first (`DIRECTIONS`), then remaining exits
 * alphabetically. Keeps exit button positions stable even if a room randomizes its exit list.
 */
export function exitOrder(exits: readonly Exit[]): Exit[] {
  const rank = (e: Exit) => {
    const word = e.direction.trim().toLowerCase();
    const at = DIRECTIONS.findIndex((names) => names.includes(word));
    return at < 0 ? DIRECTIONS.length : at;
  };
  const byName = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });
  return exits
    .map((exit, i) => ({ exit, i }))
    .sort((a, b) => rank(a.exit) - rank(b.exit) || byName.compare(a.exit.direction, b.exit.direction) || a.i - b.i)
    .map(({ exit }) => exit);
}

/**
 * Return the line ID of the latest parser disambiguation question if the player has not sent
 * any command or answer since it appeared; otherwise undefined.
 */
export function openQuestion(lines: readonly Line[]): number | undefined {
  for (let i = lines.length - 1; i >= 0; i--) {
    const line = lines[i];
    if (line.kind === "echo" || line.kind === "eval" || line.kind === "answer") return undefined;
    if ("choices" in line && line.choices) return line.id;
  }
  return undefined;
}

/** Format plain-text presence and contents lines for a room, excluding `player`. */
export function roomLines(room: Room, player?: ObjId): string[] {
  const { players, things } = inRoom(room, player);
  const lines: string[] = [];
  if (players.length > 0) {
    lines.push(`${englishList(players.map((p) => p.name))} ${players.length === 1 ? "is" : "are"} here.`);
  }
  if (things.length > 0) lines.push(`You see ${englishList(things.map((t) => t.name))} here.`);
  return lines;
}

/** Partition a room's occupants into other players and non-player objects. */
export function inRoom(room: Room, player?: ObjId): { players: RoomPlayer[]; things: Room["contents"] } {
  const players = room.players.filter((p) => p.id !== player);
  const people = new Set([...players.map((p) => p.id), ...(player === undefined ? [] : [player])]);
  return { players, things: room.contents.filter((t) => !people.has(t.id)) };
}

/** Return `"a"` or `"an"` based on the leading letter of `word`. */
export function article(word: string): string {
  return /^[aeiou]/i.test(word.trim()) ? "an" : "a";
}
