// Row-by-row editor for list and dict property values inside ValueEditor.
// Renders typed controls per item (text, number, boolean, object picker, or JSON for null and
// nested collections), supports reordering, and submits the entire collection at once.

import { useEffect, useRef, useState } from "react";
import { objValue, type ObjId, type Value } from "../../moot";
import styles from "./CollectionEditor.module.css";
import { NOT_FLOAT, NOT_JSON, ObjectPicker } from "./Fields";
import { kindOf } from "./ValueView";

/** Supported editor control kinds for collection items (`json` covers null and nested collections). */
export type ItemKind = "string" | "number" | "boolean" | "obj" | "json";

/** Draft state for a single collection item (`id: null` means no object selected yet). */
export type ItemDraft =
  | { kind: "string" | "number" | "json"; text: string }
  | { kind: "boolean"; checked: boolean }
  | { kind: "obj"; id: ObjId | null; name?: string };

/** Single list item or dict entry; `id` provides a stable React key across reorders. */
export interface Row {
  id: number;
  key: string;
  item: ItemDraft;
}

/** Item kinds and display labels for the new-item selector and row badges. */
export const ITEM_KINDS: readonly { kind: ItemKind; label: string }[] = [
  { kind: "string", label: "text" },
  { kind: "number", label: "number" },
  { kind: "boolean", label: "true/false" },
  { kind: "obj", label: "object" },
  { kind: "json", label: "JSON" },
];

const kindLabel = (kind: ItemKind) => ITEM_KINDS.find((k) => k.kind === kind)!.label;

export const NO_OBJECT = "No object is chosen. Choose one or remove it.";

/** Converts a runtime value into an editable item draft. */
export function itemDraftOf(value: Value): ItemDraft {
  switch (kindOf(value)) {
    case "string":
      return { kind: "string", text: value as string };
    case "number":
      return { kind: "number", text: String(value) };
    case "boolean":
      return { kind: "boolean", checked: value === true };
    case "obj":
      return { kind: "obj", id: (value as { __obj__: ObjId }).__obj__ };
    default:
      return { kind: "json", text: JSON.stringify(value) };
  }
}

/** Creates an empty item draft for the given kind. */
export function emptyItem(kind: ItemKind): ItemDraft {
  switch (kind) {
    case "boolean":
      return { kind, checked: false };
    case "obj":
      return { kind, id: null };
    default:
      return { kind, text: "" };
  }
}

/** Converts a list or dict value into ordered editable rows. */
export function rowsOf(value: Value[] | { [key: string]: Value }): Row[] {
  const entries: [string, Value][] = Array.isArray(value) ? value.map((item) => ["", item]) : Object.entries(value);
  return entries.map(([key, item], id) => ({ id, key, item: itemDraftOf(item) }));
}

/** Parses an item draft into a value, or returns a validation error. */
export function itemValue(item: ItemDraft): { value: Value } | { error: string } {
  switch (item.kind) {
    case "string":
      return { value: item.text };
    case "number": {
      const text = item.text.trim();
      return text && Number.isFinite(Number(text)) ? { value: Number(text) } : { error: NOT_FLOAT };
    }
    case "boolean":
      return { value: item.checked };
    case "obj":
      return item.id === null ? { error: NO_OBJECT } : { value: objValue(item.id) };
    case "json":
      try {
        return { value: JSON.parse(item.text) as Value };
      } catch {
        return { error: NOT_JSON };
      }
  }
}

/** Validation error attached to either a dict row's key or its item value. */
export interface RowProblem {
  text: string;
  at: "key" | "item";
}

/** Parsed collection value, or a summary error plus per-row errors keyed by `Row.id`. */
export type RowsParsed = { value: Value } | { error: string; rows: Record<number, RowProblem> };

export function valueOfRows(kind: "list" | "dict", rows: readonly Row[]): RowsParsed {
  const problems: Record<number, RowProblem> = {};
  const said: string[] = [];
  const items: Value[] = [];
  const dict: { [key: string]: Value } = {};
  const keys = new Map<string, number>(); // Maps each seen dict key to its first row index.
  rows.forEach((row, i) => {
    const parsed = itemValue(row.item);
    let problem: RowProblem | null = null;
    if (kind === "dict" && row.key === "") problem = { text: "It has no key.", at: "key" };
    else if (kind === "dict" && keys.has(row.key))
      problem = { text: `Entry ${keys.get(row.key)! + 1} has that key already.`, at: "key" };
    else if ("error" in parsed) problem = { text: parsed.error, at: "item" };
    if (problem !== null) {
      problems[row.id] = problem;
      said.push(`${kind === "list" ? "Item" : "Entry"} ${i + 1}: ${problem.text}`);
    }
    if (kind === "dict" && row.key !== "" && !keys.has(row.key)) keys.set(row.key, i);
    if (problem !== null || !("value" in parsed)) return;
    if (kind === "list") items.push(parsed.value);
    else dict[row.key] = parsed.value;
  });
  if (said.length > 0) {
    const more = said.length > 1 ? ` (And ${said.length - 1} more, as marked.)` : "";
    return { error: `${said[0]}${more}`, rows: problems };
  }
  return { value: kind === "list" ? items : dict };
}

/** Estimates textarea row count for `text` assuming wrapping at `width` columns, capped at `most`. */
function rowsFor(text: string, width: number, most: number): number {
  const rows = text.split("\n").reduce((n, line) => n + Math.max(1, Math.ceil(line.length / width)), 0);
  return Math.min(most, Math.max(1, rows));
}

/** Live validation error for a non-empty JSON draft. */
const jsonProblem = (item: ItemDraft): RowProblem | null =>
  item.kind === "json" && item.text.trim() !== "" && "error" in itemValue(item) ? { text: NOT_JSON, at: "item" } : null;

interface ItemControlProps {
  id: string;
  /** Accessible control label (for example, "Item 2 of friends"). */
  label: string;
  item: ItemDraft;
  invalid: boolean;
  describedBy: string;
  onChange: (item: ItemDraft) => void;
  onSubmit: () => void;
}

/** Renders the input control matching an item draft's kind. */
function ItemControl({ id, label, item, invalid, describedBy, onChange, onSubmit }: ItemControlProps) {
  const common = {
    id,
    "aria-describedby": describedBy,
    "aria-invalid": invalid ? true : undefined,
  };
  switch (item.kind) {
    case "string":
      return (
        <textarea
          {...common}
          className={`field ${styles.text}`}
          aria-label={label}
          value={item.text}
          rows={rowsFor(item.text, 24, 6)}
          onChange={(e) => onChange({ kind: "string", text: e.target.value })}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault(); // Enter saves; Shift+Enter starts a new line
              onSubmit();
            }
          }}
        />
      );
    case "number":
      return (
        <input
          {...common}
          className={`field ${styles.number}`}
          type="number"
          step="any"
          inputMode="decimal"
          aria-label={label}
          value={item.text}
          onChange={(e) => onChange({ kind: "number", text: e.target.value })}
        />
      );
    case "boolean":
      return (
        <label className={styles.check}>
          <input
            {...common}
            type="checkbox"
            aria-label={label}
            checked={item.checked}
            onChange={(e) => onChange({ kind: "boolean", checked: e.target.checked })}
          />
          <code aria-hidden="true">{String(item.checked)}</code>
        </label>
      );
    case "obj":
      return (
        <>
          <label htmlFor={id} className="visually-hidden">
            {label}
          </label>
          <ObjectPicker
            {...common}
            name={label.toLowerCase()}
            choice={item}
            onChange={(d) => d.kind === "obj" && onChange(d)}
          />
        </>
      );
    case "json":
      return (
        <textarea
          {...common}
          className={`field mono ${styles.json}`}
          aria-label={label}
          value={item.text}
          rows={rowsFor(item.text, 28, 8)}
          placeholder='[1, 2], {"a": 1} or null'
          spellCheck={false}
          autoCapitalize="none"
          autoCorrect="off"
          onChange={(e) => onChange({ kind: "json", text: e.target.value })}
          onKeyDown={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
              e.preventDefault();
              onSubmit();
            }
          }}
        />
      );
  }
}

interface Props {
  /** Prefix for generated control element IDs. */
  id: string;
  /** Property name used in accessible labels. */
  name: string;
  kind: "list" | "dict";
  rows: readonly Row[];
  /** Per-row validation errors keyed by `Row.id` from the last save attempt. */
  problems?: Record<number, RowProblem>;
  onChange: (rows: Row[]) => void;
  /** Called when the user submits from a row input (for example, Enter in a text row). */
  onSubmit: () => void;
  /** Focus the first row control (or the add button if empty) on initial mount. */
  autoFocus?: boolean;
}

/** Row-by-row editor for a list or dict value with reorder, remove, and add controls. */
export function CollectionRows({ id, name, kind, rows, problems = {}, onChange, onSubmit, autoFocus }: Props) {
  const unit = kind === "list" ? "item" : "entry";
  const part = (row: Row, which: "key" | "value" | "up" | "down" | "remove" | "problem" | "kind") =>
    `${id}-${row.id}-${which}`;
  const first = (row: Row) => part(row, kind === "dict" ? "key" : "value");
  const [newKind, setNewKind] = useState<ItemKind>(() => rows[rows.length - 1]?.item.kind ?? "string");
  // Element ID to focus after the next render (for example, following focus when a row moves).
  const focus = useRef<string | null>(autoFocus ? (rows[0] ? first(rows[0]) : `${id}-add`) : null);

  useEffect(() => {
    if (focus.current === null) return;
    document.getElementById(focus.current)?.focus();
    focus.current = null;
  });

  const setRow = (i: number, change: Partial<Row>) =>
    onChange(rows.map((row, j) => (j === i ? { ...row, ...change } : row)));

  function add() {
    const row: Row = { id: rows.reduce((most, r) => Math.max(most, r.id + 1), 0), key: "", item: emptyItem(newKind) };
    focus.current = first(row);
    onChange([...rows, row]);
  }

  function remove(i: number) {
    const next = rows.filter((_, j) => j !== i);
    const after = next[i] ?? next[i - 1];
    focus.current = after ? part(after, "remove") : `${id}-add`;
    onChange(next);
  }

  function move(i: number, by: -1 | 1) {
    const j = i + by;
    const next = [...rows];
    [next[i], next[j]] = [next[j], next[i]];
    // Keep focus on the clicked move button unless the row hits the boundary where that button disables.
    const atEnd = j === 0 || j === rows.length - 1;
    focus.current = part(rows[i], by < 0 !== atEnd ? "up" : "down");
    onChange(next);
  }

  return (
    <div className={styles.collection} data-kind={kind}>
      {rows.length === 0 ? (
        <p className={styles.none}>{kind === "list" ? "No items." : "No entries."}</p>
      ) : (
        <ol className={styles.rows} aria-label={kind === "list" ? `Items of ${name}` : `Entries of ${name}`}>
          {rows.map((row, i) => {
            const n = i + 1;
            const problem = problems[row.id] ?? jsonProblem(row.item);
            const problemId = problem ? part(row, "problem") : undefined;
            return (
              <li key={row.id} className={styles.row} data-kind={row.item.kind}>
                {kind === "dict" && (
                  <input
                    id={part(row, "key")}
                    className={`field mono ${styles.key}`}
                    aria-label={`Key ${n} of ${name}`}
                    aria-invalid={problem?.at === "key" ? true : undefined}
                    aria-describedby={problem?.at === "key" ? problemId : undefined}
                    placeholder="key"
                    value={row.key}
                    spellCheck={false}
                    autoCapitalize="none"
                    autoCorrect="off"
                    onChange={(e) => setRow(i, { key: e.target.value })}
                  />
                )}
                <span className={styles.item}>
                  <span id={part(row, "kind")} className={styles.kind}>
                    {kindLabel(row.item.kind)}
                  </span>
                  <span className={styles.control}>
                    <ItemControl
                      id={part(row, "value")}
                      label={kind === "list" ? `Item ${n} of ${name}` : `Value ${n} of ${name}`}
                      item={row.item}
                      invalid={problem?.at === "item"}
                      describedBy={[part(row, "kind"), problem?.at === "item" ? problemId : ""].join(" ").trim()}
                      onChange={(item) => setRow(i, { item })}
                      onSubmit={onSubmit}
                    />
                  </span>
                </span>
                <span className={styles.tools}>
                  <button
                    type="button"
                    id={part(row, "up")}
                    className={`button ${styles.tool}`}
                    aria-label={`Move ${unit} ${n} up`}
                    title="Move it up"
                    disabled={i === 0}
                    onClick={() => move(i, -1)}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    id={part(row, "down")}
                    className={`button ${styles.tool}`}
                    aria-label={`Move ${unit} ${n} down`}
                    title="Move it down"
                    disabled={i === rows.length - 1}
                    onClick={() => move(i, 1)}
                  >
                    ↓
                  </button>
                  <button
                    type="button"
                    id={part(row, "remove")}
                    className={`button ${styles.tool}`}
                    aria-label={`Remove ${unit} ${n}`}
                    title="Remove it"
                    onClick={() => remove(i)}
                  >
                    ✕
                  </button>
                </span>
                {problem && (
                  <p id={problemId} className={styles.problem}>
                    {problem.text}
                  </p>
                )}
              </li>
            );
          })}
        </ol>
      )}
      <div className={styles.add}>
        <select
          className={`field ${styles.newKind}`}
          aria-label={`Kind of the new ${unit}`}
          value={newKind}
          onChange={(e) => setNewKind(e.target.value as ItemKind)}
        >
          {ITEM_KINDS.map((k) => (
            <option key={k.kind} value={k.kind}>
              {k.label}
            </option>
          ))}
        </select>
        <button type="button" id={`${id}-add`} className="button" onClick={add}>
          Add {unit}
        </button>
      </div>
    </div>
  );
}
