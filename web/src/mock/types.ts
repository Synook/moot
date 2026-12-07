// Shared internal and exported types and formatting helpers for the in-browser mock server.

import {
  partText,
  type Declaration,
  type ObjId,
  type Part,
  type Ref,
  type Task,
  type TaskId,
  type Value,
} from "../moot";

export interface MockProp {
  value: Value;
  owner: ObjId;
  perms: string;
  /** False when overriding a property defined on an ancestor. */
  defines: boolean;
}

export interface MockVerb {
  source: string;
  /** Command patterns defined on this verb, or `null` when inherited from an overridden verb. */
  commands: string[] | null;
  owner: ObjId;
  perms: string;
  history: { version: number; author: ObjId; saved_at: string; source: string }[];
}

export interface MockDeclared extends Declaration {
  name: string;
  default?: Value;
}

export interface MockObject {
  id: ObjId;
  name: string;
  parent: ObjId | null;
  owner: ObjId;
  location: ObjId | null;
  fertile: boolean;
  wizard: boolean;
  props: Record<string, MockProp>;
  verbs: Record<string, MockVerb>;
  /** Declared properties in display order for descendant creation forms. */
  declares?: MockDeclared[];
  /** Whether this prototype appears in the gallery. */
  gallery?: boolean;
}

/** Mock task record (`at` is next run time in epoch milliseconds). */
export interface MockTask {
  id: TaskId;
  kind: Task["kind"];
  object: ObjId;
  verb: string;
  owner: ObjId;
  at: number | null;
  enabled?: boolean;
  failures?: number;
  /** Schedule cadence: interval in seconds (`every`) or a cron expression (`cron`). */
  every?: number | null;
  cron?: string | null;
}

export interface Account {
  login: string;
  /** `null` for accounts that sign in only via OIDC or passkeys. */
  password: string | null;
  player: ObjId;
  created_at: string;
  last_seen: string | null;
  /** Linked OIDC provider identity, if any. */
  identity?: MockIdentity | null;
  /** Terms acceptance timestamp (epoch ms) and version hash, if accepted. */
  accepted?: { at: number; hash: string };
  /** Whether login is disabled and the optional admin reason. */
  disabled?: boolean;
  disabled_reason?: string | null;
}

/** Mock player report record (`where` is room ID or `null`; `created` is epoch ms). */
export interface MockReport {
  id: number;
  reporter: ObjId;
  text: string;
  where: ObjId | null;
  created: number;
  resolved: boolean;
  /** Resolution timestamp in epoch milliseconds. */
  resolvedAt?: number;
  /** Snapshot of the reported message (`sent` in epoch milliseconds). */
  message?: { sender: ObjId; name: string; sent: number; text: string };
  /** Admin who resolved the report and their resolution note. */
  resolvedBy?: ObjId;
  note?: string;
}

/** Audit entry for a core lock change (`at` in epoch milliseconds). */
export interface MockCoreChange {
  locked: boolean;
  by: ObjId;
  at: number;
}

/**
 * Per-inbox copy of a player message (`sent` in epoch milliseconds).
 * Messages sent by `owner` are stored as read.
 */
export interface MockMessage {
  owner: ObjId;
  number: number;
  sender: ObjId;
  recipient: ObjId;
  text: string;
  sent: number;
  read: boolean;
}

/** Linked external OIDC identity (provider name, stable subject ID, and display username). */
export interface MockIdentity {
  provider: string;
  subject: string;
  username: string | null;
}

/** Pending OIDC sign-up waiting for the user to choose a login (`at` in epoch milliseconds). */
export interface MockPending {
  subject: string;
  username: string | null;
  invite: string | null;
  at: number;
}

/** Redirect URLs returned by the mock OIDC callback matching the gateway. */
export type Landing =
  | "/"
  | "/?linked=1"
  | "/?signup=oidc"
  | "/?error=signup-closed"
  | `/?error=invite&invite=${string}`
  | "/?error=identity-taken"
  | "/?error=already-linked"
  | "/?error=disabled";

/** Mock exit record: direction, exit object ID, and destination room ID. */
export interface MockExit {
  direction: string;
  id: ObjId;
  /** Destination room ID, or `null` if unconnected. */
  to: ObjId | null;
}

/** Mock invite record (`expires` in epoch milliseconds, or `null` if non-expiring). */
export interface MockInvite {
  id: number;
  code: string;
  /** Remaining sign-ups allowed, or `null` for unlimited. */
  uses_left: number | null;
  expires: number | null;
  note: string;
  created_by: ObjId;
  /** Creation timestamp in epoch milliseconds. */
  created?: number;
  used_by: string[];
}

export interface MockOptions {
  loggedIn?: "merlin" | "alice";
  /** Send room descriptions as `kind: "room"` events, emit location events, and seed a second room (garden). */
  roomEvents?: boolean;
  /** With `roomEvents`, emit core-25 style per-line room text events followed by a structured `room` event. */
  core25?: boolean;
  /** Emit a `changed` event for the room after a `;` eval command. */
  changedEvents?: boolean;
  /** OIDC provider display name, if enabled. */
  provider?: string;
  /** Disable password sign-up so accounts are created only through OIDC (`--oidc-only`). */
  oidcOnly?: boolean;
  /** Start with the core objects locked. */
  coreLock?: boolean;
}

/** Refusal message when modifying a locked core object. */
export const coreLockedError = (id: ObjId) =>
  `#${id} is part of the locked core. A wizard can unlock the core in the Admin pane.`;

/** Interactive `prompt` event sent by the gateway (`choices` is populated for `which()`). */
export interface MockPrompt {
  type: "prompt";
  text: string;
  task: string;
  from: Ref | null;
  owner: Ref | null;
  choices?: Ref[];
}

/** Ordinal words accepted as disambiguation choices (matching server `ORDINALS`). */
export const MOCK_ORDINALS = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"];

/** Format a `which()` disambiguation prompt matching the server wording. */
export function whichText(words: string, things: readonly Ref[]): string {
  const names = things.map((t) => `${t.name} (#${t.id})`);
  return `Which "${words}" do you mean: ${names.slice(0, -1).join(", ")} or ${names[names.length - 1]}?`;
}

/** Build a text event payload with both plain `text` and structured `parts`. */
export function told(...parts: Part[]): { text: string; parts: Part[] } {
  return { text: parts.map(partText).join(""), parts };
}

/** Join parts into an English list (`a`, `a and b`, `a, b and c`). */
export function listed(names: readonly Part[]): Part[] {
  return names.flatMap((name, i) => (i === 0 ? [name] : [i === names.length - 1 ? " and " : ", ", name]));
}

/** Merge adjacent string parts and drop empty strings. */
export function joinWords(parts: readonly Part[]): Part[] {
  const out: Part[] = [];
  for (const part of parts) {
    const last = out[out.length - 1];
    if (typeof part === "string" && typeof last === "string") out[out.length - 1] = last + part;
    else if (part !== "") out.push(part);
  }
  return out;
}

/** Interleave `between` between consecutive `items`. */
export function joined(items: readonly Part[], between: string): Part[] {
  return items.flatMap((item, i) => (i === 0 ? [item] : [between, item]));
}

/** Error message when a `which()` answer does not match any offered choice. */
export const notAChoice = (answer: string) =>
  `"${answer}" is not one of the choices. Choose one of them, or type a command.`;

export interface MockRequest {
  method: string;
  path: string;
  body: unknown;
}

/** Wrapper for non-JSON HTTP responses (such as HTML guides or plain-text 404s). */
export class PlainText {
  readonly text: string;
  readonly type: string;
  constructor(text: string, type = "text/plain; charset=utf-8") {
    this.text = text;
    this.type = type;
  }
}

export type Reply = [status: number, body?: unknown];

/** Plain-text 404 reply matching the gateway's static fallback. */
export const notFound = (): Reply => [404, new PlainText("Not Found")];

export const DAY = 86_400_000;
export const at = (day: number) => new Date(Date.UTC(2026, 9, day, 12, 0)).toISOString();
