// Shared editor header controls, command-pattern editor, and verb diagnostic helpers.

import type { ReactNode } from "react";
import type { ObjectMembers } from "../../editorChunk";
import {
  api,
  ApiError,
  countLabel,
  severity,
  type Diagnostic,
  type ObjId,
  type Ref as ObjRef,
  type Severity,
  type Verb,
} from "../../moot";
import { IconButton } from "../common/icons";
import styles from "./VerbEditor.module.css";

/** Target verb to open in the editor, with optional initial line and draft settings. */
export interface EditorTarget {
  object: ObjId;
  verb: string;
  line?: number;
  /** True for a new, unsaved verb initialized from a boilerplate template. */
  isNew?: boolean;
  /** Initial command patterns for an unsaved verb. */
  commands?: readonly string[];
  /**
   * Derived child object from which an inherited verb was opened.
   * When set and permitted (`schedulesOn`), the schedule control targets this instance instead of the defining object.
   */
  on?: ObjId;
  /** Incremented on each open request so re-selecting the same verb jumps to `line` again. */
  seq: number;
}

export interface EditorState {
  dirty: boolean;
  /** Formatted label of the currently open verb (e.g. `#12.look`), or null. */
  label: string | null;
}

/** Returns true if `error` is a 404 ApiError. */
export const isGone = (error: unknown) => error instanceof ApiError && error.status === 404;

/** Empty-state prompt shown when no verb or property is open. */
export const NOTHING_OPEN = "Nothing open. Choose a verb or a text property in Objects.";

/** Error shown when attempting to save a read-only verb. */
export const NOT_YOURS = "This verb isn't yours to change.";

/** Status messages for server-side verb formatting. */
export const FORMATTING = "Formatting…";
export const FORMATTED = "Formatted. Save to keep it.";
export const ALREADY_FORMATTED = "The code is formatted already.";
/** Warning shown when local edits occur during formatting and the formatted result is discarded. */
export const CHANGED_WHILE_FORMATTING =
  "You changed the code while the server formatted it, so your changes stay as they are. Press Format again.";

/** Empty-state view for the editor pane. */
export function EditorEmpty() {
  return (
    <div className={styles.empty}>
      <h2>Editor</h2>
      <p className="muted">{NOTHING_OPEN}</p>
    </div>
  );
}

/** Header button that closes the open item while keeping the editor pane visible. */
export function CloseButton({ onClose }: { onClose: () => void }) {
  return (
    <IconButton
      icon="close"
      className={styles.close}
      label="Close"
      title="Close it and keep the pane"
      onClick={onClose}
    />
  );
}

/** Tooltips for the maximize and restore header buttons. */
export const MAXIMIZE_TITLE = "Show the editor alone. Esc brings back the other panes.";
export const RESTORE_TITLE = "Restore the panes as they were (Esc)";

/** Header button toggling full-workspace editor maximize/restore mode. */
export function MaximizeButton({ maximized, onToggle }: { maximized: boolean; onToggle: () => void }) {
  return (
    <IconButton
      icon={maximized ? "restore" : "maximize"}
      className={styles.maximize}
      label={maximized ? "Restore" : "Maximize"}
      title={maximized ? RESTORE_TITLE : MAXIMIZE_TITLE}
      onClick={onToggle}
    />
  );
}

/** Right-aligned header controls: optional overflow menu, maximize/restore toggle, and close button. */
export function EditorControls({
  onClose,
  maximized = false,
  onMaximize,
  more,
}: {
  onClose?: () => void;
  maximized?: boolean;
  onMaximize?: () => void;
  more?: ReactNode;
}) {
  if (!onClose && !onMaximize && !more) return null;
  return (
    <span className={styles.controls}>
      {more}
      {onMaximize && <MaximizeButton maximized={maximized} onToggle={onMaximize} />}
      {onClose && <CloseButton onClose={onClose} />}
    </span>
  );
}

/** Identifies a verb that was just saved (defining object ID and verb name). */
export interface SavedVerb {
  object: ObjId;
  verb: string;
}

export interface VerbEditorHandle {
  focus(): void;
  /** Re-runs diagnostics when another editor tab saves a verb that may affect this one. */
  recheck?(saved: SavedVerb): void;
}

export const verbLabel = (object: ObjId, verb: string) => `#${object}.${verb}`;

export interface Loaded {
  object: ObjId;
  verb: string;
  info: Verb | null; // null until a new verb is first saved
  savedSource: string;
  savedCommands: string;
  savedInherits: boolean; // whether command patterns are inherited in the saved state
}

export const commandsText = (commands: readonly string[]) => commands.join("\n");
export const splitCommands = (text: string) =>
  text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

const template = (verb: string) => `def ${verb}():\n    pass\n`;

/** Converts a server format-rejection syntax error into a full-line Diagnostic on `source`. */
export function syntaxDiagnostic(source: string, line: number, message: string): Diagnostic {
  const text = source.split("\n")[line - 1] ?? "";
  const end = [...text].length + 1; // diagnostic columns are 1-based Unicode code points
  return { line, col: 1, end_line: line, end_col: end, message, severity: "error", code: "invalid-syntax" };
}

/** Formats a status message summarizing diagnostics after an action (e.g. "Saved. No problems."). */
export const foundLabel = (what: string, found: readonly Diagnostic[]) =>
  found.length ? `${what}, with ${countLabel(found)}.` : `${what}. No problems.`;

/** Display names for diagnostic severities (styled uppercase via CSS, copied/read as capitalized). */
export const SEVERITY_NAMES: Record<Severity, string> = {
  error: "Error",
  warning: "Warning",
  info: "Info",
  hint: "Hint",
};

/** Formats a diagnostic for accessible labels and clipboard copy. */
export const diagnosticText = (d: Diagnostic) =>
  `${SEVERITY_NAMES[severity(d.severity)]}, line ${d.line}, column ${d.col}: ${d.message}${d.code ? ` (${d.code})` : ""}`;

/** Joins command patterns with middle dots for the collapsed summary, or returns "none". */
export const commandsSummary = (text: string) => splitCommands(text).join(" · ") || "none";

/** Formats the command inheritance source label (e.g. "inherited from generic room's look (#3)"). */
export const inheritedLabel = (from: ObjRef | null | undefined, verb: string) =>
  from ? `inherited from ${verbOf(from, verb)}` : "none inherited";

/** Formats a verb reference with its defining object (e.g. "generic room's look (#3)"). */
export const verbOf = (from: ObjRef, verb: string) => `${from.name}'s ${verb} (#${from.id})`;

/**
 * Collapsible header row for a verb's command patterns.
 * Shows a truncated summary when collapsed and the textarea label when expanded; uses a per-editor `id`
 * and verb-qualified accessible labels because multiple editor tabs stay mounted simultaneously.
 */
export function CommandsToggle({
  id,
  verb,
  open,
  commands,
  inherited,
  onToggle,
  inherit,
}: {
  id: string;
  verb: string;
  open: boolean;
  commands: string;
  /** Inheritance source text from `inheritedLabel`, or null when the verb defines its own commands. */
  inherited: string | null;
  onToggle: () => void;
  /** Optional checkbox control to toggle command inheritance. */
  inherit?: ReactNode;
}) {
  const summary = commandsSummary(commands);
  return (
    <div className={styles.commandsRow}>
      <button
        type="button"
        className={styles.commandsToggle}
        aria-expanded={open}
        aria-controls={id}
        onClick={onToggle}
      >
        Commands <span className="visually-hidden">of {verb}</span>
        {!open && (
          <span className={styles.commandsSummary}>{inherited === null ? summary : `${inherited}: ${summary}`}</span>
        )}
      </button>
      <label className={styles.commandsHint} htmlFor={id} hidden={!open}>
        {inherited === null ? (
          <>
            <span className="visually-hidden">Commands of {verb}</span> (one pattern per line, such as look at
            &lt;thing&gt;)
          </>
        ) : (
          <>
            <span className="visually-hidden">Commands of {verb}</span>: {inherited}
          </>
        )}
      </label>
      {inherit}
    </div>
  );
}

export async function load(target: EditorTarget): Promise<{ loaded: Loaded; source: string; commands: string }> {
  if (target.isNew) {
    const loaded = {
      object: target.object,
      verb: target.verb,
      info: null,
      savedSource: "",
      savedCommands: "",
      savedInherits: false,
    };
    return { loaded, source: template(target.verb), commands: commandsText(target.commands ?? []) };
  }
  const info = await api.verb(target.object, target.verb);
  const object = typeof info.defined_on === "number" ? info.defined_on : target.object;
  const commands = commandsText(info.commands ?? []);
  const savedInherits = info.inherits === true;
  return {
    loaded: { object, verb: target.verb, info, savedSource: info.source, savedCommands: commands, savedInherits },
    source: info.source,
    commands,
  };
}

/**
 * Returns a lazily fetched, memoized loader for an object's property and verb names (used for `this.` completions).
 * Retries on subsequent calls if a previous fetch failed.
 */
export function membersOf(object: ObjId | undefined): () => Promise<ObjectMembers | null> {
  let asked: Promise<ObjectMembers | null> | null = null;
  return () => {
    if (object === undefined) return Promise.resolve(null);
    asked ??= api.object(object).then(
      (view) => ({ props: view.props.map((p) => p.name), verbs: view.verbs.map((v) => v.name) }),
      () => {
        asked = null;
        return null;
      },
    );
    return asked;
  };
}

