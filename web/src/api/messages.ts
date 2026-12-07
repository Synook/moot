// Direct-message inbox and conversation card types and parsers.

import { isRecord, objectId, toDate, whole } from "./format";
import { PART_KINDS, playerStatus, type NamePart, type When } from "./types";

/** Default client-side message length limit (mirrors server `Sizes.max_message`). */
export const MAX_MESSAGE = 2000;

/** Sender perspective in an inbox or conversation card. */
export type From = "me" | "them";

/**
 * One conversation row in an `@inbox` card: the other participant (with status if still a player,
 * or `#id` with generic kind if recycled), unread count, and latest message preview.
 */
export interface InboxRow {
  with: NamePart;
  unread: number;
  latest: { from: From; sent_at: number; text: string };
}

/** `@inbox` card payload, ordered newest conversation first. */
export interface InboxCard {
  conversations: InboxRow[];
}

/**
 * One message in a `@read` card. `number` is the inbox index used by `@delete message` and
 * `@report message`; `other` is set when listing unread messages across all senders.
 */
export interface Letter {
  number: number;
  from: From;
  sent_at: number;
  text: string;
  new: boolean;
  other?: NamePart;
}

/**
 * `@read` card payload: the other participant (or null for bare `@read` across all senders),
 * messages ordered oldest first, and whether older messages exist (`earlier`).
 */
export interface LettersCard {
  with: NamePart | null;
  messages: Letter[];
  earlier: boolean;
}

const moment = (value: unknown): number | null => (typeof value === "number" && Number.isFinite(value) ? value : null);

/** Validates a card object reference (`{ id, name, kind, status? }`), returning null if malformed. */
export function cardPart(value: unknown): NamePart | null {
  if (!isRecord(value)) return null;
  const id = objectId(value.id);
  const kind = PART_KINDS.find((k) => k === value.kind);
  if (id === null || !kind || typeof value.name !== "string" || !value.name) return null;
  const status = kind === "player" ? playerStatus(value.status) : undefined;
  return status ? { id, name: value.name, kind, status } : { id, name: value.name, kind };
}

const fromOf = (value: unknown): From | null => (value === "me" || value === "them" ? value : null);

/** Validates an `@inbox` card payload, returning null if any conversation entry is malformed. */
export function inboxCard(value: unknown): InboxCard | null {
  if (!isRecord(value) || !Array.isArray(value.conversations)) return null;
  const conversations: InboxRow[] = [];
  for (const c of value.conversations) {
    if (!isRecord(c) || !isRecord(c.latest)) return null;
    const other = cardPart(c.with);
    const unread = whole(c.unread);
    const from = fromOf(c.latest.from);
    const sentAt = moment(c.latest.sent_at);
    if (!other || unread === null || !from || sentAt === null || typeof c.latest.text !== "string") return null;
    conversations.push({ with: other, unread, latest: { from, sent_at: sentAt, text: c.latest.text } });
  }
  return { conversations };
}

/**
 * Validates a `@read` card payload, returning null if malformed.
 * When `with` is null (all-senders unread view), every message must carry `other` and `earlier` is always false.
 */
export function lettersCard(value: unknown): LettersCard | null {
  if (!isRecord(value) || !Array.isArray(value.messages) || !("with" in value)) return null;
  const other = value.with === null ? null : cardPart(value.with);
  if (value.with !== null && !other) return null;
  const messages: Letter[] = [];
  for (const m of value.messages) {
    if (!isRecord(m)) return null;
    const number = whole(m.number);
    const from = fromOf(m.from);
    const sentAt = moment(m.sent_at);
    if (number === null || !from || sentAt === null || typeof m.text !== "string") return null;
    const letter: Letter = { number, from, sent_at: sentAt, text: m.text, new: m.new === true };
    if (other === null) {
      const whose = cardPart(m.other);
      if (!whose) return null;
      letter.other = whose;
    }
    messages.push(letter);
  }
  return { with: other, messages, earlier: other !== null && value.earlier === true };
}

/** Formats elapsed time since `when` using the largest whole unit (e.g. "just now", "3 hours ago"). */
export function agoLabel(when: When, now = Date.now()): string {
  const date = toDate(when);
  if (!date) return String(when);
  const seconds = Math.max(0, Math.floor((now - date.getTime()) / 1000));
  for (const [size, unit] of [
    [86400, "day"],
    [3600, "hour"],
    [60, "minute"],
  ] as const) {
    if (seconds >= size) {
      const n = Math.floor(seconds / size);
      return `${n} ${unit}${n === 1 ? "" : "s"} ago`;
    }
  }
  return "just now";
}

