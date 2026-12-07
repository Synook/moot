// Lazy loader for the CodeMirror bundle (`editor/editor.ts`, built as
// `dist/assets/editor-*.js`) so the initial screen omits it. No non-editor
// module imports from `editor/` at runtime (enforced by `editorChunk.test.tsx`).
// `CodeEditor` renders loading/error fallbacks; `useEditorChunk` returns null
// until loaded so callers can fall back to plain text controls.

import { lazy, Suspense, useEffect, useSyncExternalStore, type ComponentType } from "react";
import type { CodeEditorProps } from "./editor/CodeEditor";

export type { CodeCompletion, CodeEditorHandle, CodeEditorProps } from "./editor/CodeEditor";
export type { ObjectMembers } from "./editor/completion";
export type { EvalStart } from "./editor/EvalLine";

/** Module exports of the lazy-loaded editor chunk. */
export type EditorChunk = typeof import("./editor/editor");

let chunk: EditorChunk | null = null;
let loading: Promise<EditorChunk> | null = null;
const listeners = new Set<() => void>();

/** Loads the editor chunk on first call, retrying after a failed load. */
export function loadEditor(): Promise<EditorChunk> {
  loading ??= import("./editor/editor").then(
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

const unsubscribed = () => () => {};

/**
 * Returns the editor chunk once loaded while `wanted` is true, triggering a
 * load when needed and returning `null` while loading, on failure, or when unwanted.
 */
export function useEditorChunk(wanted: boolean): EditorChunk | null {
  const now = useSyncExternalStore(wanted ? subscribe : unsubscribed, () => (wanted ? chunk : null));
  useEffect(() => {
    if (wanted) loadEditor().catch(() => {}); // Callers fall back to plain controls when unloaded.
  }, [wanted]);
  return now;
}

const LazyCodeEditor = lazy<ComponentType<CodeEditorProps>>(() =>
  loadEditor().then(
    (loaded) => ({ default: loaded.CodeEditor }),
    () => ({ default: DidNotLoad }),
  ),
);

/** Fallback rendered when the editor chunk fails to load (e.g. after a new deploy). */
function DidNotLoad() {
  return (
    <p className="code-loading problem" role="alert">
      The editor did not load. Reload the page to try again.
    </p>
  );
}

/** Lazy-loaded wrapper around `editor/CodeEditor` with loading and error fallbacks. */
export function CodeEditor(props: CodeEditorProps) {
  return (
    <Suspense fallback={<p className="code-loading muted">Loading the editor…</p>}>
      <LazyCodeEditor {...props} />
    </Suspense>
  );
}
