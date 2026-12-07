// Table editor for an object's `declarations` property (name, type, description, and optional default).
// Supports adding, removing, and reordering rows (which defines form field order), and saves the full
// dict with PUT while surfacing server-side `check_declarations` errors.

import { useEffect, useId, useState, type FormEvent, type ReactNode } from "react";
import {
  api,
  DECLARATIONS,
  DECLARED_TYPES,
  errorText,
  isDeclarableName,
  isDeclaredType,
  isObjValue,
  isRecord,
  type DeclaredType,
  type ObjId,
  type PropInfo,
  type Value,
} from "../../moot";
import styles from "./DeclarationsEditor.module.css";
import { fromDraft, isMessage, liveError, MESSAGE_NAME_HINT, ObjectPicker, toDraft, type Draft } from "./Fields";
import { kindOf } from "./ValueView";

/** Property name and inferred type seeded when clicking "Declare" on a property row. */
export interface Declaring {
  name: string;
  type: DeclaredType;
}

/** Option labels for each declared type in the type selector. */
const TYPE_NAMES: Record<DeclaredType, string> = {
  str: "str: a line of text",
  text: "text: lines of text",
  int: "int: a whole number",
  float: "float: a number",
  bool: "bool: true or false",
  list: "list",
  dict: "dict",
  obj: "obj: an object",
};

/** Infers a declared type from a runtime property value (defaults `null` to `"obj"`). */
export function declaredTypeOf(value: Value | undefined): DeclaredType {
  switch (kindOf(value)) {
    case "string":
      return (value as string).includes("\n") ? "text" : "str";
    case "number":
      return Number.isInteger(value) ? "int" : "float";
    case "boolean":
      return "bool";
    case "list":
      return "list";
    case "dict":
      return "dict";
    default:
      return "obj";
  }
}

/** Checks whether `value` matches `type`, following server default rules (ints are valid floats). */
export function fitsType(type: DeclaredType, value: Value): boolean {
  switch (type) {
    case "str":
    case "text":
      return typeof value === "string";
    case "int":
      return Number.isInteger(value);
    case "float":
      return typeof value === "number" && Number.isFinite(value);
    case "bool":
      return typeof value === "boolean";
    case "list":
      return Array.isArray(value);
    case "dict":
      return kindOf(value) === "dict";
    case "obj":
      return value === null || isObjValue(value);
  }
}

/** Summarizes a `declarations` dict as `{ name: type }` for compact display in the property table. */
export function declarationsSummary(value: Value): Value {
  if (kindOf(value) !== "dict") return value;
  return Object.fromEntries(
    Object.entries(value as Record<string, Value>).map(([name, d]) => [
      name,
      isRecord(d) && typeof d.type === "string" ? d.type : d,
    ]),
  );
}

/** Editable row for one declaration (`type: ""` if unrecognized; `fallback: null` if no default). */
export interface DeclarationRow {
  id: number;
  name: string;
  type: DeclaredType | "";
  description: string;
  fallback: Draft | null;
}

/** Converts a `declarations` property value into ordered editable rows (empty if not a dict). */
export function declarationRows(value: Value | undefined): DeclarationRow[] {
  if (kindOf(value) !== "dict") return [];
  return Object.entries(value as Record<string, Value>).map(([name, d], id) => {
    const declaration: Record<string, Value> = isRecord(d) && !isObjValue(d) ? (d as Record<string, Value>) : {};
    const type = isDeclaredType(declaration.type) ? declaration.type : "";
    const description = typeof declaration.description === "string" ? declaration.description : "";
    const fallback = "default" in declaration ? toDraft(type || "str", declaration.default) : null;
    return { id, name, type, description, fallback };
  });
}

/** Validation error targeting a declaration row's name, type, or default field. */
export interface DeclarationProblem {
  at: "name" | "type" | "default";
  text: string;
}

export const NOT_A_NAME = "A property's name is a Python identifier, such as colour. It can't be a keyword or id.";

/** Parses declaration rows into a `declarations` dict, or returns a summary error and per-row errors. */
export function declarationsOf(
  rows: readonly DeclarationRow[],
): { value: Record<string, Value> } | { error: string; rows: Record<number, DeclarationProblem> } {
  const problems: Record<number, DeclarationProblem> = {};
  const said: string[] = [];
  const value: Record<string, Value> = {};
  const names = new Map<string, number>(); // Maps each seen declaration name to its first row index.
  rows.forEach((row, i) => {
    const name = row.name.trim();
    let problem: DeclarationProblem | null = null;
    let fallback: { value: Value } | null = null;
    if (!name) problem = { at: "name", text: "It has no name." };
    else if (!isDeclarableName(name)) problem = { at: "name", text: NOT_A_NAME };
    else if (names.has(name)) problem = { at: "name", text: `Declaration ${names.get(name)! + 1} is named that.` };
    else if (row.type === "") problem = { at: "type", text: "Choose its type." };
    else if (row.fallback !== null) {
      const parsed = fromDraft(row.type, row.fallback);
      if ("error" in parsed) problem = { at: "default", text: parsed.error };
      else fallback = parsed;
    }
    if (name && !names.has(name)) names.set(name, i);
    if (problem !== null) {
      problems[row.id] = problem;
      said.push(`Declaration ${i + 1}: ${problem.text}`);
      return;
    }
    value[name] = {
      type: row.type,
      description: row.description,
      ...(fallback === null ? {} : { default: fallback.value }),
    };
  });
  if (said.length > 0) {
    const more = said.length > 1 ? ` (And ${said.length - 1} more, as marked.)` : "";
    return { error: `${said[0]}${more}`, rows: problems };
  }
  return { value };
}

/** Adapts a row's default draft when its type changes, preserving compatible values or plain text. */
function retyped(row: DeclarationRow, to: DeclaredType): Draft | null {
  if (row.fallback === null) return null;
  const json = (type: DeclaredType | "") => type === "list" || type === "dict";
  const before = row.type ? fromDraft(row.type, row.fallback) : null;
  if (before && "value" in before && fitsType(to, before.value)) return toDraft(to, before.value);
  const fresh = toDraft(to, undefined);
  // Preserve plain-text drafts across non-JSON text types (for example, "5" from str to int).
  if (row.fallback.kind === "text" && fresh.kind === "text" && !json(row.type) && !json(to)) return row.fallback;
  return fresh;
}

interface Status {
  text: string;
  tone: "error" | "busy";
}

interface Props {
  objectId: ObjId;
  /** Object name used in the form's accessible label and intro copy. */
  objectName: string;
  /** Existing `declarations` property, or `null` if the object does not define one yet. */
  prop: PropInfo | null;
  /** Property seeded via row "Declare"; appended or focused whenever `seedSeq` changes. */
  seed?: Declaring | null;
  seedSeq?: number;
  /** Called after saving with the list of newly declared property names. */
  onSaved: (declared: string[]) => void;
  onClose: () => void;
}

export function DeclarationsEditor({ objectId, objectName, prop, seed = null, seedSeq = 0, onSaved, onClose }: Props) {
  const id = useId();
  const part = (row: DeclarationRow, which: string) => `${id}-${row.id}-${which}`;
  const addId = `${id}-add`;
  const [rows, setRows] = useState<DeclarationRow[]>(() => declarationRows(prop?.value));
  const [problems, setProblems] = useState<Record<number, DeclarationProblem>>({});
  const [checking, setChecking] = useState(false); // Re-validates rows on edit after a failed save.
  const [status, setStatus] = useState<Status | null>(null);
  const [busy, setBusy] = useState(false);
  // Element ID to focus after render (object wrapper ensures repeating the same ID still retriggers).
  const [focus, setFocus] = useState<{ id: string } | null>(() =>
    seed ? null : { id: rows[0] ? part(rows[0], "name") : addId },
  );
  const [seen, setSeen] = useState<number | null>(null); // Last processed seedSeq.

  const nextId = (all: readonly DeclarationRow[]) => all.reduce((most, r) => Math.max(most, r.id + 1), 0);

  // Handle "Declare" from a property row by focusing the existing declaration or appending a new one.
  if (seed && seedSeq !== seen) {
    setSeen(seedSeq);
    const there = rows.find((r) => r.name.trim() === seed.name);
    if (there) setFocus({ id: part(there, "description") });
    else {
      const row: DeclarationRow = {
        id: nextId(rows),
        name: seed.name,
        type: seed.type,
        description: "",
        fallback: null,
      };
      setRows([...rows, row]);
      setFocus({ id: part(row, "description") });
    }
  }

  useEffect(() => {
    if (focus !== null) (document.getElementById(focus.id) ?? document.getElementById(addId))?.focus();
  }, [focus, addId]);

  /** Updates row state and refreshes validation feedback when live checking is active. */
  function update(next: DeclarationRow[]) {
    setRows(next);
    if (!checking) return;
    const found = declarationsOf(next);
    setProblems("rows" in found ? found.rows : {});
    setStatus("error" in found ? { text: `Not saved: ${found.error}`, tone: "error" } : null);
  }

  const setRow = (i: number, change: Partial<DeclarationRow>) =>
    update(rows.map((row, j) => (j === i ? { ...row, ...change } : row)));

  function add() {
    const row: DeclarationRow = { id: nextId(rows), name: "", type: "str", description: "", fallback: null };
    update([...rows, row]);
    setFocus({ id: part(row, "name") });
  }

  function remove(i: number) {
    const next = rows.filter((_, j) => j !== i);
    const after = next[i] ?? next[i - 1];
    update(next);
    setFocus({ id: after ? part(after, "remove") : addId });
  }

  function move(i: number, by: -1 | 1) {
    const j = i + by;
    const next = [...rows];
    [next[i], next[j]] = [next[j], next[i]];
    // Keep focus on the clicked move button unless the row hits the boundary where that button disables.
    const atEnd = j === 0 || j === rows.length - 1;
    update(next);
    setFocus({ id: part(rows[i], by < 0 !== atEnd ? "up" : "down") });
  }

  async function save(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    const found = declarationsOf(rows);
    if ("error" in found) {
      setProblems(found.rows);
      setChecking(true);
      setStatus({ text: `Not saved: ${found.error}`, tone: "error" });
      return;
    }
    setProblems({});
    setBusy(true);
    setStatus({ text: "Saving…", tone: "busy" });
    const before = new Set(declarationRows(prop?.value).map((row) => row.name));
    try {
      if (prop) await api.setProp(objectId, DECLARATIONS, found.value);
      else await api.addProp(objectId, { name: DECLARATIONS, value: found.value, perms: "rc" });
      onSaved(Object.keys(found.value).filter((name) => !before.has(name)));
      onClose();
    } catch (error) {
      setStatus({ text: `Not saved: ${errorText(error)}`, tone: "error" });
      setBusy(false);
    }
  }

  return (
    <form
      className={styles.editor}
      aria-label={`Declarations of ${objectName}`}
      onSubmit={save}
      onKeyDown={(e) => {
        if (e.key === "Escape" && !busy) onClose();
      }}
      noValidate
    >
      <p className={styles.intro}>
        What a form offers to set on {objectName} and what is made from it. Each row gives a property&rsquo;s type,
        what it is for and its default, if any.
      </p>
      {rows.length === 0 ? (
        <p className={styles.none}>It declares nothing.</p>
      ) : (
        <div className={styles.wrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th scope="col" className={styles.name}>
                  Name
                </th>
                <th scope="col" className={styles.type}>
                  Type
                </th>
                <th scope="col" className={styles.description}>
                  Description
                </th>
                <th scope="col" className={styles.default}>
                  Default
                </th>
                <th scope="col" className={styles.tools}>
                  <span className="visually-hidden">Order</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, i) => {
                const label = row.name.trim() || `declaration ${i + 1}`;
                const problem = problems[row.id] ?? null;
                const problemAt = (at: DeclarationProblem["at"]) => (problem?.at === at ? problem : null);
                const said = (at: DeclarationProblem["at"]) =>
                  problemAt(at) && (
                    <p id={part(row, "problem")} className={styles.problem}>
                      {problemAt(at)!.text}
                    </p>
                  );
                const invalid = (at: DeclarationProblem["at"]) =>
                  problemAt(at) ? { "aria-invalid": true, "aria-describedby": part(row, "problem") } : {};
                const message = isMessage(row.name.trim());
                const nameDescribed = [problemAt("name") ? part(row, "problem") : "", message ? part(row, "message") : ""]
                  .join(" ")
                  .trim();
                return (
                  <tr key={row.id}>
                    <td className={styles.name} data-label="Name">
                      <input
                        id={part(row, "name")}
                        className="field mono"
                        aria-label={`Name of declaration ${i + 1}`}
                        value={row.name}
                        spellCheck={false}
                        autoCapitalize="none"
                        autoCorrect="off"
                        disabled={busy}
                        onChange={(e) => setRow(i, { name: e.target.value })}
                        {...invalid("name")}
                        aria-describedby={nameDescribed || undefined}
                      />
                      {said("name")}
                      {message && (
                        <p id={part(row, "message")} className={styles.hint}>
                          {MESSAGE_NAME_HINT}
                        </p>
                      )}
                    </td>
                    <td className={styles.type} data-label="Type">
                      <select
                        className="field"
                        aria-label={`Type of ${label}`}
                        value={row.type}
                        disabled={busy}
                        onChange={(e) => {
                          const type = e.target.value as DeclaredType;
                          setRow(i, { type, fallback: retyped(row, type) });
                        }}
                        {...invalid("type")}
                      >
                        {row.type === "" && (
                          <option value="" disabled>
                            choose a type
                          </option>
                        )}
                        {DECLARED_TYPES.map((type) => (
                          <option key={type} value={type}>
                            {TYPE_NAMES[type]}
                          </option>
                        ))}
                      </select>
                      {said("type")}
                    </td>
                    <td className={styles.description} data-label="Description">
                      <input
                        id={part(row, "description")}
                        className="field"
                        aria-label={`Description of ${label}`}
                        placeholder="What it is for"
                        value={row.description}
                        disabled={busy}
                        onChange={(e) => setRow(i, { description: e.target.value })}
                      />
                    </td>
                    <td className={styles.default} data-label="Default">
                      <DefaultControl
                        id={part(row, "default")}
                        label={label}
                        row={row}
                        disabled={busy}
                        invalid={invalid("default")}
                        onChange={(fallback) => setRow(i, { fallback })}
                        onSet={() => setFocus({ id: part(row, "default") })}
                      />
                      {said("default")}
                    </td>
                    <td className={styles.tools}>
                      <button
                        type="button"
                        id={part(row, "up")}
                        className={`button ${styles.tool}`}
                        aria-label={`Move ${label} up`}
                        title="Move it up, so a form offers it sooner"
                        disabled={busy || i === 0}
                        onClick={() => move(i, -1)}
                      >
                        ↑
                      </button>
                      <button
                        type="button"
                        id={part(row, "down")}
                        className={`button ${styles.tool}`}
                        aria-label={`Move ${label} down`}
                        title="Move it down, so a form offers it later"
                        disabled={busy || i === rows.length - 1}
                        onClick={() => move(i, 1)}
                      >
                        ↓
                      </button>
                      <button
                        type="button"
                        id={part(row, "remove")}
                        className={`button ${styles.tool}`}
                        aria-label={`Remove ${label}`}
                        title="Stop declaring it. The property stays."
                        disabled={busy}
                        onClick={() => remove(i)}
                      >
                        ✕
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <span className={styles.buttons}>
        <button type="button" id={addId} className="button" disabled={busy} onClick={add}>
          Add a declaration
        </button>
        <button type="submit" className={`button primary${busy ? " busy" : ""}`} disabled={busy}>
          Save declarations
        </button>
        <button type="button" className="button" disabled={busy} onClick={onClose}>
          Cancel
        </button>
      </span>
      {status && (
        <p className={styles.status} data-tone={status.tone} role={status.tone === "error" ? "alert" : "status"}>
          {status.text}
        </p>
      )}
    </form>
  );
}

interface DefaultProps {
  id: string;
  /** Declaration name (or fallback such as "declaration 2") used in accessible labels. */
  label: string;
  row: DeclarationRow;
  disabled: boolean;
  invalid: { "aria-invalid"?: boolean; "aria-describedby"?: string };
  onChange: (fallback: Draft | null) => void;
  /** Called when a default is added so the parent can focus the new control. */
  onSet: () => void;
}

/** Renders either a "none" placeholder with a "set" button or the typed control for a row's default. */
function DefaultControl({ id, label, row, disabled, invalid, onChange, onSet }: DefaultProps) {
  const type = row.type;
  if (row.fallback === null || type === "") {
    return (
      <span className={styles.noDefault}>
        <span className={styles.marker}>none</span>
        <button
          type="button"
          className="link"
          aria-label={`Give ${label} a default`}
          title="Give it a value that new objects start with"
          disabled={disabled || type === ""}
          onClick={() => {
            onChange(toDraft(type || "str", undefined));
            onSet();
          }}
        >
          set
        </button>
      </span>
    );
  }
  const draft = row.fallback;
  const text = draft.kind === "text" ? draft.text : "";
  const setText = (value: string) => onChange({ kind: "text", text: value });
  const live = liveError(type, draft);
  const common = {
    id,
    disabled,
    "aria-label": `Default of ${label}`,
    ...(live ? { "aria-invalid": true } : {}),
    ...invalid,
  };
  let control: ReactNode;
  switch (type) {
    case "bool":
      control = (
        <label className={styles.check}>
          <input
            {...common}
            type="checkbox"
            checked={draft.kind === "bool" && draft.checked}
            onChange={(e) => onChange({ kind: "bool", checked: e.target.checked })}
          />
          <code aria-hidden="true">{String(draft.kind === "bool" && draft.checked)}</code>
        </label>
      );
      break;
    case "obj": {
      const { "aria-label": _label, ...rest } = common;
      control = (
        <>
          <label htmlFor={id} className="visually-hidden">
            {`Default of ${label}`}
          </label>
          <ObjectPicker
            {...rest}
            name={`the default of ${label}`}
            choice={draft.kind === "obj" ? draft : { kind: "obj", id: null }}
            onChange={onChange}
          />
        </>
      );
      break;
    }
    case "int":
    case "float":
      control = (
        <input
          {...common}
          className={`field ${styles.number}`}
          type="number"
          step={type === "int" ? "1" : "any"}
          inputMode={type === "int" ? "numeric" : "decimal"}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      );
      break;
    case "text":
    case "list":
    case "dict":
      control = (
        <textarea
          {...common}
          className={`field${type === "text" ? "" : " mono"} ${styles.long}`}
          rows={Math.min(6, Math.max(1, text.split("\n").length))}
          value={text}
          spellCheck={type === "text"}
          onChange={(e) => setText(e.target.value)}
        />
      );
      break;
    default:
      control = <input {...common} className="field" value={text} onChange={(e) => setText(e.target.value)} />;
  }
  return (
    <span className={styles.withDefault}>
      {control}
      <button
        type="button"
        className="link"
        aria-label={`No default for ${label}`}
        title="Remove the default"
        disabled={disabled}
        onClick={() => onChange(null)}
      >
        none
      </button>
      {live && <span className={styles.problem}>{live}</span>}
    </span>
  );
}
