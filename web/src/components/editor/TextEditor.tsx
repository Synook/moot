// Property editor using CodeMirror for plain strings and structured JSON values.
// Validates JSON syntax before saving via PUT, enforces read-only and locked-core
// permissions with actionable save feedback, and notifies the workspace via `onGone`
// when a target property returns 404.

import { useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState, type Ref } from "react";
import { CodeEditor, type CodeEditorHandle } from "../../editorChunk";
import { api, CORE_LOCKED, errorText, type Diagnostic, type ObjId, type PropInfo, type Value } from "../../moot";
import { ObjChip } from "../objects/ObjChip";
import { CloseButton, EditorControls, isGone, type EditorState, type VerbEditorHandle } from "./VerbEditor";
import styles from "./VerbEditor.module.css";

/** Target property to edit as plain text or formatted JSON. */
export interface TextTarget {
  object: ObjId;
  prop: string;
  json?: boolean;
  /** Incremented on each open request to force reloads. */
  seq: number;
}

/** Formats an object property reference (e.g. `#7.note`). */
export const textLabel = (object: ObjId, prop: string) => `#${object}.${prop}`;

/** Error shown when attempting to save a read-only property. */
export const NOT_YOURS_PROP = "This property isn't yours to change.";

/** Formats a property value as pretty-printed JSON with 2-space indentation. */
export const jsonDoc = (value: Value) => JSON.stringify(value, null, 2);

/** Parses `text` as JSON and returns the 1-based line, column, and error message on failure, or null if valid. */
export function jsonProblem(text: string): { message: string; line: number; col: number } | null {
  try {
    JSON.parse(text);
    return null;
  } catch (error) {
    const message = errorText(error);
    const lineCol = message.match(/line (\d+) column (\d+)/);
    if (lineCol) return { message, line: Number(lineCol[1]), col: Number(lineCol[2]) };
    const position = message.match(/position (\d+)/);
    const offset = position ? Math.min(Number(position[1]), text.length) : text.length;
    const before = text.slice(0, offset).split("\n");
    return { message, line: before.length, col: Array.from(before[before.length - 1]).length + 1 };
  }
}

interface Loaded {
  object: ObjId;
  prop: string;
  json: boolean;
  info: PropInfo;
  saved: string;
}

interface Status {
  text: string;
  tone: "ok" | "error" | "busy" | "plain";
}

interface Props {
  target: TextTarget;
  onStateChange?: (state: EditorState) => void;
  /** Called after saving a property on `object`. */
  onSaved?: (object: ObjId) => void;
  /** Closes the open property while keeping the editor pane visible. */
  onClose?: () => void;
  /** Whether the editor is maximized across the workspace, and its toggle handler. */
  maximized?: boolean;
  onMaximize?: () => void;
  /** Called on 404 when opening a missing property so the parent can close the tab. */
  onGone?: () => void;
  /** Whether the current player is a wizard (used to distinguish locked-core properties from unowned ones). */
  wizard?: boolean;
  ref?: Ref<VerbEditorHandle>;
}

export function TextEditor({
  target,
  onStateChange,
  onSaved,
  onClose,
  maximized,
  onMaximize,
  onGone,
  wizard = false,
  ref,
}: Props) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [docKey, setDocKey] = useState(0);
  const [status, setStatus] = useState<Status | null>(null);
  const [busy, setBusy] = useState(false);
  const code = useRef<CodeEditorHandle | null>(null);
  // Reuse an in-flight fetch for the same target across React StrictMode effect re-runs.
  const loading = useRef<{ target: TextTarget; info: Promise<PropInfo> } | null>(null);
  const gone = useRef(onGone);
  useEffect(() => {
    gone.current = onGone;
  });

  useImperativeHandle(ref, () => ({ focus: () => code.current?.focus() }), []);

  useEffect(() => {
    let cancelled = false;
    const label = textLabel(target.object, target.prop);
    const json = target.json === true;
    const info = loading.current?.target === target ? loading.current.info : api.prop(target.object, target.prop);
    loading.current = { target, info };
    info.then(
      (info) => {
        if (cancelled) return;
        if (!json && typeof info.value !== "string") {
          setLoadError(`${label} is not text. Edit it in Objects.`);
          return;
        }
        if (json && (!info.readable || info.value === undefined)) {
          setLoadError(`${label} is not readable.`);
          return;
        }
        const doc = json ? jsonDoc(info.value ?? null) : (info.value as string);
        setLoaded({ object: target.object, prop: target.prop, json, info, saved: doc });
        setText(doc);
        setStatus(null);
        setLoadError(null);
        setDocKey((k) => k + 1);
      },
      (error) => {
        if (cancelled) return;
        if (isGone(error) && gone.current) gone.current();
        else setLoadError(`Could not open ${label}: ${errorText(error)}`);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [target]);

  const locked = loaded?.info.locked === true;
  const editable = !locked && (loaded?.info.writable ?? false);
  const lockedForWizard = locked && wizard;
  const readOnlyWhy = lockedForWizard ? CORE_LOCKED : NOT_YOURS_PROP;
  const dirty = loaded !== null && editable && text !== loaded.saved;
  const label = loaded ? textLabel(loaded.object, loaded.prop) : null;
  const problem = useMemo(() => (loaded?.json ? jsonProblem(text) : null), [loaded, text]);
  const diagnostics = useMemo<Diagnostic[]>(
    () => (problem ? [{ line: problem.line, col: problem.col, message: problem.message, severity: "error" }] : []),
    [problem],
  );

  useEffect(() => {
    onStateChange?.({ dirty, label });
  }, [dirty, label, onStateChange]);

  const save = useCallback(async () => {
    if (!loaded || busy) return;
    if (!editable) {
      setStatus({ text: readOnlyWhy, tone: "error" });
      return;
    }
    const saving = text;
    let value: Value = saving;
    if (loaded.json) {
      try {
        value = JSON.parse(saving) as Value;
      } catch (error) {
        setStatus({ text: `Not saved. It is not JSON yet. ${errorText(error)}`, tone: "error" });
        return;
      }
    }
    setBusy(true);
    setStatus({ text: "Saving…", tone: "busy" });
    try {
      const info = await api.setProp(loaded.object, loaded.prop, value);
      setLoaded({ ...loaded, info: info ?? loaded.info, saved: saving });
      setStatus({ text: "Saved.", tone: "ok" });
      onSaved?.(loaded.object);
    } catch (error) {
      setStatus({ text: `Not saved: ${errorText(error)}`, tone: "error" });
    } finally {
      setBusy(false);
    }
  }, [loaded, busy, editable, readOnlyWhy, text, onSaved]);

  if (!loaded) {
    return (
      <div className={styles.empty}>
        {loadError && onClose && <CloseButton onClose={onClose} />}
        <p className={loadError ? "problem" : "muted"} role={loadError ? "alert" : undefined}>
          {loadError ?? "Opening…"}
        </p>
      </div>
    );
  }

  const lines = text.split("\n").length;
  const what = loaded.json ? "JSON" : "Text";
  return (
    <div className={styles.editor}>
      <header className={styles.head}>
        <EditorControls onClose={onClose} maximized={maximized} onMaximize={onMaximize} />
        <h2 className={styles.title}>
          <code>{label}</code>
          {dirty && (
            <span className={styles.dirty} title="Not saved">
              {" "}
              ●<span className="visually-hidden">(unsaved changes)</span>
            </span>
          )}
        </h2>
        <p className={styles.meta}>
          {loaded.json ? "The value, as JSON, of " : "Text of "}
          <ObjChip id={loaded.object} />
          {", owner "}
          <ObjChip id={loaded.info.owner.id} name={loaded.info.owner.name} />
          {`, perms ${loaded.info.perms || "none"}`}
          {lockedForWizard ? (
            <span className={styles.badge} title={CORE_LOCKED}>
              locked core
            </span>
          ) : (
            !editable && <span className={styles.badge}>read-only</span>
          )}
        </p>
      </header>

      <div className={styles.code}>
        <CodeEditor
          ref={code}
          language={loaded.json ? "json" : "text"}
          doc={loaded.saved}
          docKey={docKey}
          autoFocus
          readOnly={!editable}
          diagnostics={diagnostics}
          label={`${what} of ${label}`}
          onChange={setText}
          onSave={() => void save()}
        />
      </div>

      <div className={styles.toolbar}>
        <button
          type="button"
          className={`button primary large${busy ? " busy" : ""}`}
          disabled={editable && (busy || !dirty)}
          aria-disabled={!editable || undefined}
          onClick={() => void save()}
          title={editable ? "Save (Ctrl+Enter)" : readOnlyWhy}
        >
          Save property <span className="visually-hidden">{label}</span>
        </button>
        <button
          type="button"
          className="button"
          disabled={busy || !dirty}
          onClick={() => {
            setText(loaded.saved);
            setStatus(null);
            setDocKey((k) => k + 1);
          }}
        >
          Undo changes <span className="visually-hidden">to {label}</span>
        </button>
        <span className={styles.meta}>
          {lines} {lines === 1 ? "line" : "lines"}, {text.length} characters
        </span>
        <span className={styles.hint}>
          <kbd>Ctrl</kbd>+<kbd>Enter</kbd> saves, <kbd>Esc</kbd> returns to the console
        </span>
      </div>

      {problem && editable && (
        <p className={styles.status} data-tone="plain">
          Not JSON yet, at line {problem.line}: {problem.message}
        </p>
      )}
      {status && (
        <p className={styles.status} data-tone={status.tone} role={status.tone === "error" ? "alert" : "status"}>
          {status.text}
        </p>
      )}
    </div>
  );
}
