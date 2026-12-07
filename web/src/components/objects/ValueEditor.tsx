// Inline editor for undeclared property values, choosing a control by runtime value kind
// (growing textarea, number input, checkbox, null type-switcher, CollectionRows, or ObjectPicker)
// with an option to switch any value to raw JSON editing.

import { useId, useState, type FormEvent, type KeyboardEvent } from "react";
import { errorText, objValue, type ObjId, type Value } from "../../moot";
import { CollectionRows, rowsOf, valueOfRows, type Row, type RowProblem, type RowsParsed } from "./CollectionEditor";
import { NOT_FLOAT, notJson, ObjectPicker, type Draft, type Parsed } from "./Fields";
import styles from "./ValueEditor.module.css";
import { kindOf } from "./ValueView";

export { isLongText, kindOf, LONG_TEXT, ValueView, type ValueKind } from "./ValueView";

/** Serializes `value` as compact JSON, or 2-space indented JSON when longer than 60 characters. */
function jsonText(value: Value): string {
  const line = JSON.stringify(value);
  return line.length > 60 ? JSON.stringify(value, null, 2) : line;
}

/** In-progress editor state discriminated by control kind. */
export type ValueDraft =
  | { kind: "string" | "number" | "json"; text: string }
  | { kind: "boolean"; checked: boolean }
  | { kind: "null" }
  | { kind: "list" | "dict"; rows: Row[] }
  | Extract<Draft, { kind: "obj" }>;

export function draftOf(value: Value): ValueDraft {
  const kind = kindOf(value);
  switch (kind) {
    case "string":
      return { kind, text: value as string };
    case "number":
      return { kind, text: String(value) };
    case "boolean":
      return { kind, checked: value === true };
    case "null":
      return { kind };
    case "obj":
      return { kind, id: (value as { __obj__: ObjId }).__obj__ };
    case "list":
    case "dict":
      return { kind, rows: rowsOf(value as Value[] | { [key: string]: Value }) };
  }
}

/** Target types offered when replacing a `null` value, paired with their initial drafts. */
const SET_TO: readonly { label: string; draft: ValueDraft }[] = [
  { label: "text", draft: { kind: "string", text: "" } },
  { label: "number", draft: { kind: "number", text: "" } },
  { label: "true or false", draft: { kind: "boolean", checked: false } },
  { label: "list", draft: { kind: "list", rows: [] } },
  { label: "dict", draft: { kind: "dict", rows: [] } },
  { label: "object", draft: { kind: "obj", id: null } },
];

/** Parses `draft` into a runtime value, or returns a validation error (with per-row errors for collections). */
export function valueOfDraft(draft: ValueDraft): Parsed | RowsParsed {
  switch (draft.kind) {
    case "string":
      return { value: draft.text };
    case "number": {
      const text = draft.text.trim();
      return text && Number.isFinite(Number(text)) ? { value: Number(text) } : { error: NOT_FLOAT };
    }
    case "boolean":
      return { value: draft.checked };
    case "null":
      return { value: null };
    case "obj":
      return { value: draft.id === null ? null : objValue(draft.id) };
    case "list":
    case "dict":
      return valueOfRows(draft.kind, draft.rows);
    case "json":
      try {
        return { value: JSON.parse(draft.text) as Value };
      } catch {
        return { error: notJson(draft.text) };
      }
  }
}

/** Estimates textarea row count for `text` assuming wrapping at `width` columns, capped at `most`. */
function rowsFor(text: string, width: number, most: number): number {
  const rows = text.split("\n").reduce((n, line) => n + Math.max(1, Math.ceil(line.length / width)), 0);
  return Math.min(most, Math.max(1, rows));
}

interface Props {
  /** Property name used in accessible labels. */
  name: string;
  value: Value;
  /** Saves the parsed value; rejections display an error and keep the editor open. */
  onSave: (value: Value) => Promise<void>;
  onCancel: () => void;
}

/** Renders an inline form for editing a property value using a kind-appropriate control. */
export function ValueEditor({ name, value, onSave, onCancel }: Props) {
  const id = useId();
  const [draft, setDraft] = useState<ValueDraft>(() => draftOf(value));
  const [error, setError] = useState<string | null>(null);
  const [problems, setProblems] = useState<Record<number, RowProblem>>({});
  const [checking, setChecking] = useState(false); // Re-validates collection rows on edit after a failed save.
  const [busy, setBusy] = useState(false);
  const label = `Value of ${name}`;

  async function save(e?: FormEvent) {
    e?.preventDefault();
    if (busy) return;
    const parsed = valueOfDraft(draft);
    if ("error" in parsed) {
      setError(parsed.error);
      setProblems("rows" in parsed ? parsed.rows : {});
      setChecking("rows" in parsed);
      return;
    }
    setBusy(true);
    setError(null);
    setProblems({});
    try {
      await onSave(parsed.value);
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  }

  /** Cancels editing on Escape (ObjectPicker consumes the first Escape when clearing a search query). */
  function onKeyDown(e: KeyboardEvent) {
    if (e.key === "Escape") onCancel();
  }

  /** Switches the editor to raw JSON mode using the current valid draft or the original value. */
  function asJson() {
    const parsed = valueOfDraft(draft);
    setDraft({ kind: "json", text: jsonText("value" in parsed ? parsed.value : value) });
    setError(null);
    setProblems({});
  }

  const setText = (text: string) => {
    if ("text" in draft) setDraft({ ...draft, text });
    if (draft.kind === "json") {
      const parsed = valueOfDraft({ ...draft, text });
      setError("error" in parsed ? parsed.error : null);
    }
  };

  /** Updates collection rows and refreshes validation errors when live checking is active. */
  const setRows = (rows: Row[]) => {
    if (draft.kind !== "list" && draft.kind !== "dict") return;
    setDraft({ kind: draft.kind, rows });
    if (!checking) return;
    const parsed = valueOfRows(draft.kind, rows);
    setError("error" in parsed ? parsed.error : null);
    setProblems("rows" in parsed ? parsed.rows : {});
  };

  let control;
  switch (draft.kind) {
    case "string":
      control = (
        <textarea
          className={`field ${styles.grow}`}
          aria-label={label}
          value={draft.text}
          rows={rowsFor(draft.text, 28, 8)}
          autoFocus
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault(); // Enter saves; Shift+Enter starts a new line
              void save();
            }
          }}
        />
      );
      break;
    case "number":
      control = (
        <input
          className={`field ${styles.number}`}
          type="number"
          step="any"
          inputMode="decimal"
          aria-label={label}
          value={draft.text}
          autoFocus
          onChange={(e) => setText(e.target.value)}
        />
      );
      break;
    case "boolean":
      control = (
        <label className={styles.check}>
          <input
            type="checkbox"
            aria-label={label}
            checked={draft.checked}
            autoFocus
            onChange={(e) => setDraft({ kind: "boolean", checked: e.target.checked })}
          />
          <code aria-hidden="true">{String(draft.checked)}</code>
        </label>
      );
      break;
    case "null":
      control = (
        <span className={styles.setTo}>
          <span className={styles.marker}>null</span>
          <label htmlFor={`${id}-set`}>set to</label>
          <select
            id={`${id}-set`}
            className="field"
            aria-label={`Set ${name} to`}
            value=""
            autoFocus
            onChange={(e) => {
              const choice = SET_TO.find((s) => s.label === e.target.value);
              if (choice) setDraft(choice.draft);
            }}
          >
            <option value="">a kind of value…</option>
            {SET_TO.map((s) => (
              <option key={s.label} value={s.label}>
                {s.label}
              </option>
            ))}
          </select>
        </span>
      );
      break;
    case "obj":
      control = (
        <ObjectPicker id={`${id}-obj`} name={name} choice={draft} onChange={(d) => d.kind === "obj" && setDraft(d)} />
      );
      break;
    case "list":
    case "dict":
      control = (
        <CollectionRows
          id={`${id}-rows`}
          name={name}
          kind={draft.kind}
          rows={draft.rows}
          problems={problems}
          onChange={setRows}
          onSubmit={() => void save()}
          autoFocus
        />
      );
      break;
    default:
      control = (
        <textarea
          className={`field mono ${styles.json}`}
          aria-label={label}
          aria-invalid={error ? true : undefined}
          value={draft.text}
          rows={rowsFor(draft.text, 32, 10)}
          spellCheck={false}
          autoCapitalize="none"
          autoCorrect="off"
          autoFocus
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
              e.preventDefault();
              void save();
            }
          }}
        />
      );
  }

  return (
    <form
      className={styles.editor}
      onSubmit={save}
      onKeyDown={onKeyDown}
      aria-label={`Change ${name}`}
      data-kind={draft.kind}
      noValidate
    >
      {/* Visually hidden label for ObjectPicker's search input. */}
      {draft.kind === "obj" && (
        <label htmlFor={`${id}-obj`} className="visually-hidden">
          {label}
        </label>
      )}
      {control}
      <span className={styles.buttons}>
        <button type="submit" className={`button primary${busy ? " busy" : ""}`} disabled={busy}>
          Save
        </button>
        <button type="button" className="button" onClick={onCancel}>
          Cancel
        </button>
        {draft.kind !== "json" && (
          <button type="button" className="link" onClick={asJson} title="Edit it as JSON, for any kind of value">
            as JSON
          </button>
        )}
      </span>
      {error && (
        <p className="problem" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}
