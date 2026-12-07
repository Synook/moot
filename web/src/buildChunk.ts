// Lazy loader and React hook for the Build-mode panes (`components/buildPanes.ts`,
// built as `dist/assets/buildPanes-*.js`) so the login screen and Play mode omit
// them. Loads on demand via `useBuildPanes` or during idle time via
// `prefetchBuildPanes`; failed loads require a full page reload because Chromium
// caches rejected dynamic imports and a newer deploy may have renamed the chunk.

import { useEffect, useState, useSyncExternalStore } from "react";

/** Module exports of the lazy-loaded Build-mode panes chunk. */
export type BuildPanes = typeof import("./components/buildPanes");

let chunk: BuildPanes | null = null;
let loading: Promise<BuildPanes> | null = null;
const listeners = new Set<() => void>();

/** Loads the Build-mode panes chunk on first call, retrying after a failed load. */
export function loadBuildPanes(): Promise<BuildPanes> {
  loading ??= import("./components/buildPanes").then(
    (loaded) => {
      chunk = loaded;
      listeners.forEach((listener) => listener());
      return loaded;
    },
    (error: unknown) => {
      loading = null;
      throw error;
    },
  );
  return loading;
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}

/**
 * Returns the Build-mode panes chunk once loaded (`null` until then), triggering
 * a fetch when `wanted` becomes true. Prefetch failures are silent; `failed` is
 * set only when a `wanted` load fails.
 */
export function useBuildPanes(wanted: boolean): { panes: BuildPanes | null; failed: boolean } {
  const panes = useSyncExternalStore(subscribe, () => chunk);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    loadBuildPanes().catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, [wanted]);
  return { panes, failed: failed && panes === null };
}

/** Max wait (ms) before prefetching even if the browser stays busy. */
export const IDLE_TIMEOUT = 5000;
/** Fallback prefetch delay (ms) when `requestIdleCallback` is unavailable (e.g. Safari). */
export const IDLE_FALLBACK = 2000;

/** Prefetches the Build-mode panes when the browser is idle. Returns a cancel function. */
export function prefetchBuildPanes(): () => void {
  if (chunk) return () => {};
  const load = () => void loadBuildPanes().catch(() => {}); // Errors surface when a pane requests the chunk.
  if (typeof window.requestIdleCallback === "function") {
    const id = window.requestIdleCallback(load, { timeout: IDLE_TIMEOUT });
    return () => window.cancelIdleCallback(id);
  }
  const timer = setTimeout(load, IDLE_FALLBACK);
  return () => clearTimeout(timer);
}

/** Reloads the page to retry after a failed Build-mode chunk load. */
export function reloadPage(): void {
  window.location.reload();
}
