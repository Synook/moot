// Small formatting, type-guard, and object-reference helpers shared by the API layer.

import type { Author, ObjId, Ref, Via, When } from "./types";

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Formats an object reference as `#12` or `Name (#12)`. */
export function refLabel(ref: Ref | ObjId | null | undefined): string {
  if (ref === null || ref === undefined) return "nothing";
  if (typeof ref === "number") return `#${ref}`;
  return `${ref.name} (#${ref.id})`;
}

/** Joins strings as an English list ("a, b and c"), matching server text formatting. */
export function englishList(words: readonly string[]): string {
  if (words.length < 2) return words.join("");
  return `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}`;
}

export function authorLabel(author: Author): string {
  if (author === null || author === undefined) return "unknown";
  if (typeof author === "string") return author;
  return refLabel(author);
}

/** Parses an ISO date string or Unix timestamp (seconds or milliseconds) into a Date, or null if invalid. */
export function toDate(when: When): Date | null {
  const date = typeof when === "number" ? new Date(when < 1e12 ? when * 1000 : when) : new Date(when);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function whenLabel(when: When): string {
  const date = toDate(when);
  if (!date) return String(when);
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** Formats the approximate time remaining until `when` (e.g. "in 3 min", or "due now" if past). */
export function untilLabel(when: When, now = Date.now()): string {
  const date = toDate(when);
  if (!date) return String(when);
  const seconds = Math.round((date.getTime() - now) / 1000);
  if (seconds <= 0) return "due now";
  if (seconds < 60) return `in ${seconds} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `in ${minutes} min`;
  const hours = Math.round(seconds / 3600);
  if (hours < 48) return `in ${hours} h`;
  return `in ${Math.round(seconds / 86400)} days`;
}

/** Wraps an object ID in the sandbox wire format `{"__obj__": id}`. */
export function objValue(id: ObjId): { __obj__: ObjId } {
  return { __obj__: id };
}

/** Returns true if `value` is a wire object reference (`{"__obj__": id}`). */
export function isObjValue(value: unknown): value is { __obj__: ObjId } {
  return (
    isRecord(value) &&
    Object.keys(value).length === 1 &&
    typeof value.__obj__ === "number" &&
    Number.isInteger(value.__obj__)
  );
}

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** Validates an `{"id", "name"}` object reference, returning null if malformed. */
export function toRef(value: unknown): Ref | null {
  const id = isRecord(value) ? objectId(value.id) : null;
  return id !== null && isRecord(value) && typeof value.name === "string" ? { id, name: value.name } : null;
}

/**
 * Validates a `via` chain (list of Refs), dropping invalid entries and returning null if empty.
 * Also accepts a single Ref for backwards compatibility with older servers.
 */
export function toVia(value: unknown): Via | null {
  const refs = (Array.isArray(value) ? value : [value]).flatMap((r) => toRef(r) ?? []);
  return refs.length > 0 ? refs : null;
}

/** Extracts an integer object ID from a number, `{"__obj__": n}`, or `{"id": n}`. */
export function objectId(value: unknown): ObjId | null {
  if (typeof value === "number" && Number.isInteger(value)) return value;
  if (isRecord(value)) {
    const id = value.__obj__ ?? value.id;
    if (typeof id === "number" && Number.isInteger(id)) return id;
  }
  return null;
}

/** Returns `value` as an array, or `[]` if it is not an array. */
export const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);

/** Returns `value` if it is a non-negative safe integer, otherwise null. */
export const whole = (value: unknown): number | null =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;


