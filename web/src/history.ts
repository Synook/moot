// Syncs the Objects pane navigation stack with browser history (`#N` hash and
// history state `{ object, trail }`) so browser Back/Forward step through viewed
// objects instead of leaving the page. Preserves pathname and query parameters
// (such as `?invite=`, `?signup=`, `?error=`, `?linked=`).

import type { ObjId } from "./moot";

/** History state for an Objects pane view: active object ID and prior navigation trail. */
export interface PaneEntry {
  object: ObjId;
  trail: ObjId[];
}

/** Decoded `popstate` target: a pane history entry, a manual `#N` hash, or the base page. */
export type Popped = { kind: "entry"; entry: PaneEntry } | { kind: "hash"; object: ObjId } | { kind: "page" };

/** Maximum number of prior object IDs retained in a history entry's trail. */
export const TRAIL_LIMIT = 50;

const isId = (value: unknown): value is ObjId => typeof value === "number" && Number.isSafeInteger(value) && value >= 0;

/** Parses `state` as a `PaneEntry` if valid, otherwise returns null. */
export function paneEntry(state: unknown = history.state): PaneEntry | null {
  if (typeof state !== "object" || state === null) return null;
  const { object, trail } = state as { object?: unknown; trail?: unknown };
  if (!isId(object)) return null;
  return { object, trail: Array.isArray(trail) ? trail.filter(isId).slice(-TRAIL_LIMIT) : [] };
}

/** Parses an object ID from a `#N` URL hash, or returns null. */
export function hashObject(hash: string = location.hash): ObjId | null {
  const match = hash.match(/^#(\d{1,15})$/);
  return match ? Number(match[1]) : null;
}

/** Builds the current path and query string with `#<object>` as the hash. */
function address(object: ObjId): string {
  return `${location.pathname}${location.search}#${object}`;
}

function state(object: ObjId, trail: readonly ObjId[]): PaneEntry {
  return { object, trail: trail.slice(-TRAIL_LIMIT) };
}

/** Pushes a new browser history entry for `object` with prior navigation `trail`. */
export function pushEntry(object: ObjId, trail: readonly ObjId[]): void {
  history.pushState(state(object, trail), "", address(object));
}

/**
 * Replaces the current history entry with `object`. Keeps the existing entry's
 * trail if it is already a pane entry so Back continues to work; otherwise uses `trail`.
 */
export function replaceEntry(object: ObjId, trail: readonly ObjId[] = []): void {
  history.replaceState(state(object, paneEntry()?.trail ?? trail), "", address(object));
}

/** Returns the initial pane entry from the URL `#N` hash and current history state, or null. */
export function entryAtLoad(): PaneEntry | null {
  const object = hashObject();
  if (object === null) return null;
  const entry = paneEntry();
  return entry && entry.object === object ? entry : { object, trail: [] };
}

/** Returns whether browser Back matches the Objects pane's current `trail`. */
export function backIsPanes(trail: readonly ObjId[]): boolean {
  const entry = paneEntry();
  return (
    entry !== null &&
    entry.trail.length > 0 &&
    entry.trail.length === trail.length &&
    entry.trail.every((id, i) => id === trail[i])
  );
}

/** Subscribes to browser `popstate` events and returns an unsubscribe function. */
export function onPop(listener: (popped: Popped) => void): () => void {
  const pop = (event: PopStateEvent) => {
    const entry = paneEntry(event.state);
    const object = hashObject();
    if (entry && entry.object === object) listener({ kind: "entry", entry });
    else if (object !== null) listener({ kind: "hash", object });
    else listener({ kind: "page" });
  };
  window.addEventListener("popstate", pop);
  return () => window.removeEventListener("popstate", pop);
}
