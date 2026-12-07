// Client-side object name cache used to display object references (`{"__obj__": id}`)
// and raw IDs (like `defined_on`) by name. Populated from server object views and
// deduplicated on-demand `GET /api/objects/{id}` lookups.

import { useEffect, useSyncExternalStore } from "react";
import { api, ApiError, type ObjectInfo, type ObjId, type Ref } from "./moot";

/** Cached names (`null` means known missing/404; absent means not yet fetched). */
const names = new Map<ObjId, string | null>();
const asking = new Map<ObjId, Promise<string | null>>();
const listeners = new Set<() => void>();
let generation = 0; // Incremented by forgetNames() to discard stale in-flight responses.

function changed(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Records object names from server references and notifies subscribers if any changed. */
export function learnNames(refs: Iterable<Ref | null | undefined>): void {
  let learnt = false;
  for (const ref of refs) {
    if (ref && names.get(ref.id) !== ref.name) {
      names.set(ref.id, ref.name);
      learnt = true;
    }
  }
  if (learnt) changed();
}

/** Records all object names present in an `ObjectInfo` payload. */
export function learnView(info: ObjectInfo): void {
  learnNames([
    info,
    info.parent,
    info.owner,
    info.location,
    ...info.contents,
    ...info.children,
    ...info.props.map((p) => p.owner),
    ...info.verbs.map((v) => v.owner),
  ]);
}

/** Returns the cached name for `id`, `null` if known missing, or `undefined` if unfetched. */
export function knownName(id: ObjId): string | null | undefined {
  return names.get(id);
}

/**
 * Fetches and caches the name of `id`, deduplicating concurrent requests.
 * Caches `null` on 404; transient errors reject without caching so later calls retry.
 */
export function lookUpName(id: ObjId): Promise<string | null> {
  const known = names.get(id);
  if (known !== undefined) return Promise.resolve(known);
  let pending = asking.get(id);
  if (!pending) {
    const asked = generation;
    const request: Promise<string | null> = api
      .object(id)
      .then(
        (info) => {
          if (asked === generation) learnView(info);
          return info.name;
        },
        (error: unknown) => {
          if (!(error instanceof ApiError && error.status === 404)) throw error;
          if (asked === generation) {
            names.set(id, null);
            changed();
          }
          return null;
        },
      )
      .finally(() => {
        if (asking.get(id) === request) asking.delete(id);
      });
    pending = request;
    asking.set(id, pending);
  }
  return pending;
}

/** Returns the name of `id` (`given` if provided, otherwise cached/fetched; `undefined` while loading). */
export function useObjectName(id: ObjId, given?: string): string | null | undefined {
  const known = useSyncExternalStore(subscribe, () => names.get(id));
  useEffect(() => {
    if (given === undefined && !names.has(id)) lookUpName(id).catch(() => {}); // Callers fall back to `#id`.
  }, [id, given]);
  return given ?? known;
}

/** Clears the name cache and invalidates in-flight lookups (used between tests). */
export function forgetNames(): void {
  generation += 1;
  names.clear();
  asking.clear();
  changed();
}
