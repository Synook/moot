// Shared typed field controls, draft conversion, validation, and ObjectPicker for declared properties.
// Used by both `CreateForm` and `DeclaredForm`, including `MessagesSection` for folding `*_msg` fields.

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import {
  api,
  errorText,
  isObjValue,
  isRecord,
  objValue,
  type DeclaredType,
  type Found,
  type ObjId,
  type Value,
} from "../../moot";
import { lookUpName } from "../../names";
import styles from "./Fields.module.css";
import { ObjChip } from "./ObjChip";

/** In-progress form value for a declared property field. */
export type Draft =
  | { kind: "text"; text: string }
  | { kind: "bool"; checked: boolean }
  | { kind: "obj"; id: ObjId | null; name?: string };

export type Parsed = { value: Value } | { error: string };

/** Declared property name and type used to parse and diff drafts. */
export interface FieldSpec {
  name: string;
  type: DeclaredType;
}

/** Returns true for message properties (`*_msg`), which forms group under Messages. */
export const isMessage = (name: string): boolean => name.endsWith("_msg");

/** Hint shown when naming a property ending in `_msg`. */
export const MESSAGE_NAME_HINT = "A name ending in _msg makes it a message, which forms list under Messages.";

/** Formats a message count label (for example, "1 message" or "8 messages"). */
export const messagesLabel = (n: number): string => `${n} ${n === 1 ? "message" : "messages"}`;

/**
 * Collapsible section for `*_msg` fields.
 * Fields unmount while collapsed; the parent form retains their drafts.
 */
export function MessagesSection({
  count,
  open,
  onToggle,
  children,
}: {
  count: number;
  open: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section className={styles.messages} aria-labelledby={`${id}-toggle`}>
      <button
        id={`${id}-toggle`}
        type="button"
        className={styles.messagesToggle}
        aria-expanded={open}
        aria-controls={open ? `${id}-fields` : undefined}
        onClick={onToggle}
      >
        Messages <span className={styles.messagesCount}>{messagesLabel(count)}</span>
      </button>
      {open && (
        <div id={`${id}-fields`} className={styles.fields}>
          <p className={styles.help}>
            What it says as people use it. {"{name}"} is who does it, {"{thing}"} what it is called, and{" "}
            {"{they}"}, {"{them}"} and {"{their}"} their pronouns. An empty one says nothing.
          </p>
          {children}
        </div>
      )}
    </section>
  );
}

/** Human-readable type labels shown beside field names. */
export const TYPE_LABELS: Record<DeclaredType, string> = {
  str: "text",
  text: "text, several lines",
  int: "whole number",
  float: "number",
  bool: "yes or no",
  list: "list, as JSON",
  dict: "dict, as JSON",
  obj: "object",
};

export const NOT_JSON = 'That is not JSON. A string needs quotes, such as "like this". An object is {"__obj__": 12}.';

/** Maps Python literal keywords to their JSON equivalents for error hints. */
const PYTHONS_WORDS: Record<string, string> = { True: "true", False: "false", None: "null" };

/** Returns a JSON parse error message, flagging Python `True`/`False`/`None` literals when present. */
export function notJson(text: string): string {
  const word = /\b(True|False|None)\b/.exec(text)?.[1];
  return word ? `That is not JSON. Write ${PYTHONS_WORDS[word]} for ${word}.` : NOT_JSON;
}
const NOT_LIST = 'That is not a list. A list is in square brackets, such as ["one", "two"].';
const NOT_DICT = 'That is not a dict. A dict is in braces, such as {"hello": "Hello to you too."}.';
const NOT_INT = "That is not a whole number, such as 3.";
export const NOT_FLOAT = "That is not a number, such as 2.5.";
const SEARCH_DELAY = 250;

/** Serializes `value` as compact JSON, or 2-space indented JSON when longer than 60 characters. */
function jsonText(value: Value): string {
  const line = JSON.stringify(value);
  return line.length > 60 ? JSON.stringify(value, null, 2) : line;
}

/** Converts a property value (or `undefined` when unset) into an initial field draft. */
export function toDraft(type: DeclaredType, value: Value | undefined): Draft {
  switch (type) {
    case "bool":
      return { kind: "bool", checked: value === true };
    case "obj":
      return { kind: "obj", id: isObjValue(value) ? value.__obj__ : null };
    case "int":
    case "float":
      return { kind: "text", text: typeof value === "number" ? String(value) : "" };
    case "list":
    case "dict":
      return { kind: "text", text: value === undefined ? (type === "list" ? "[]" : "{}") : jsonText(value) };
    case "str":
    case "text":
      return { kind: "text", text: typeof value === "string" ? value : value == null ? "" : JSON.stringify(value) };
  }
}

/** Parses JSON text and verifies that the result is a list or plain dict (not an object ref). */
export function parseJson(type: "list" | "dict", text: string): Parsed {
  let value: Value;
  try {
    value = JSON.parse(text) as Value;
  } catch {
    return { error: NOT_JSON };
  }
  if (type === "list" && !Array.isArray(value)) return { error: NOT_LIST };
  if (type === "dict" && (!isRecord(value) || isObjValue(value))) return { error: NOT_DICT };
  return { value };
}

/** Parses and validates a draft according to its declared type. */
export function fromDraft(type: DeclaredType, draft: Draft): Parsed {
  if (draft.kind === "bool") return { value: draft.checked };
  if (draft.kind === "obj") return { value: draft.id === null ? null : objValue(draft.id) };
  const text = draft.text.trim();
  switch (type) {
    case "int":
      return /^[+-]?\d+$/.test(text) && Number.isSafeInteger(Number(text))
        ? { value: Number(text) }
        : { error: NOT_INT };
    case "float":
      return text && Number.isFinite(Number(text)) ? { value: Number(text) } : { error: NOT_FLOAT };
    case "list":
    case "dict":
      return parseJson(type, draft.text);
    default:
      return { value: draft.text };
  }
}

/** Returns live validation errors while typing (only `list` and `dict` JSON validate per keystroke). */
export function liveError(type: DeclaredType, draft: Draft): string | null {
  if ((type !== "list" && type !== "dict") || draft.kind !== "text") return null;
  const parsed = parseJson(type, draft.text);
  return "error" in parsed ? parsed.error : null;
}

/** Serializes a value to deterministic JSON with sorted object keys for structural comparison. */
export function canonical(value: Value | undefined): string {
  if (value === undefined) return "undefined";
  return JSON.stringify(value, (_key, v: unknown) =>
    isRecord(v) ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))) : v,
  );
}

export function sameDraft(a: Draft | undefined, b: Draft | undefined): boolean {
  if (!a || !b || a.kind !== b.kind) return a === b;
  if (a.kind === "text") return a.text === (b as typeof a).text;
  if (a.kind === "bool") return a.checked === (b as typeof a).checked;
  return a.id === (b as typeof a).id;
}

/**
 * Computes modified values and validation errors by comparing `drafts` against `start`.
 * Ignores formatting-only changes (such as reformatted JSON) that represent the same value.
 */
export function changes(
  fields: readonly FieldSpec[],
  start: Record<string, Draft>,
  drafts: Record<string, Draft>,
): { values: Record<string, Value>; errors: Record<string, string> } {
  const values: Record<string, Value> = {};
  const errors: Record<string, string> = {};
  for (const { name, type } of fields) {
    const draft = drafts[name];
    if (!draft || sameDraft(draft, start[name])) continue;
    const parsed = fromDraft(type, draft);
    if ("error" in parsed) {
      errors[name] = parsed.error;
      continue;
    }
    const before = start[name] ? fromDraft(type, start[name]) : null;
    if (before && "value" in before && canonical(before.value) === canonical(parsed.value)) continue;
    values[name] = parsed.value;
  }
  return { values, errors };
}

/** Builds a draft map keyed by field name from initial values. */
export function draftsOf(fields: readonly (FieldSpec & { value?: Value })[]): Record<string, Draft> {
  return Object.fromEntries(fields.map((f) => [f.name, toDraft(f.type, f.value)]));
}

interface FieldProps {
  id: string;
  name: string;
  type: DeclaredType;
  description?: string;
  draft: Draft;
  onChange: (draft: Draft) => void;
  error?: string | null;
  disabled?: boolean;
  /** Optional inline note shown beside the label (for example, inheritance info). */
  note?: ReactNode;
  /** Optional content rendered below the control (for example, permissions controls). */
  children?: ReactNode;
}

/** Renders a labeled control for one declared property based on its `DeclaredType`. */
export function TypedField({
  id,
  name,
  type,
  description,
  draft,
  onChange,
  error,
  disabled,
  note,
  children,
}: FieldProps) {
  const helpId = `${id}-help`;
  const errorId = `${id}-error`;
  const describedBy = [description ? helpId : "", error ? errorId : ""].filter(Boolean).join(" ") || undefined;
  const common = {
    id,
    disabled,
    "aria-describedby": describedBy,
    "aria-invalid": error ? true : undefined,
  };
  const text = draft.kind === "text" ? draft.text : "";
  const setText = (value: string) => onChange({ kind: "text", text: value });
  const kind = <span className={styles.type}>{TYPE_LABELS[type]}</span>;

  let control: ReactNode;
  switch (type) {
    case "text":
      control = (
        <textarea
          {...common}
          className={`field ${styles.long}`}
          rows={Math.min(8, Math.max(3, text.split("\n").length))}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      );
      break;
    case "int":
    case "float":
      control = (
        <input
          {...common}
          type="number"
          step={type === "int" ? "1" : "any"}
          inputMode={type === "int" ? "numeric" : "decimal"}
          className={`field ${styles.number}`}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      );
      break;
    case "list":
    case "dict":
      control = (
        <textarea
          {...common}
          className={`field mono ${styles.json}`}
          rows={Math.min(10, Math.max(2, text.split("\n").length))}
          value={text}
          spellCheck={false}
          autoCapitalize="none"
          autoCorrect="off"
          onChange={(e) => setText(e.target.value)}
        />
      );
      break;
    case "obj":
      control = (
        <ObjectPicker
          {...common}
          name={name}
          choice={draft.kind === "obj" ? draft : { kind: "obj", id: null }}
          onChange={onChange}
        />
      );
      break;
    case "bool":
      control = null;
      break;
    default:
      control = (
        <input {...common} type="text" className="field" value={text} onChange={(e) => setText(e.target.value)} />
      );
  }

  return (
    <div className={styles.field} data-type={type}>
      {type === "bool" ? (
        <div className={styles.check}>
          <input
            {...common}
            type="checkbox"
            checked={draft.kind === "bool" && draft.checked}
            onChange={(e) => onChange({ kind: "bool", checked: e.target.checked })}
          />
          <label htmlFor={id} className={styles.name}>
            {name}
          </label>
          {kind}
          {note}
        </div>
      ) : (
        <div className={styles.head}>
          <label htmlFor={id} className={styles.name}>
            {name}
          </label>
          {kind}
          {note}
        </div>
      )}
      {description && (
        <p id={helpId} className={styles.help}>
          {description}
        </p>
      )}
      {control}
      {error && (
        <p id={errorId} className={styles.error} role="alert">
          {error}
        </p>
      )}
      {children}
    </div>
  );
}

interface PickerProps {
  id: string;
  name: string;
  choice: Extract<Draft, { kind: "obj" }>;
  onChange: (draft: Draft) => void;
  /** Placeholder text shown when no object is selected. */
  none?: string;
  disabled?: boolean;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean;
}

/** Parses an object ID from `#12` or `12`, returning `null` if invalid. */
export function numberIn(text: string): ObjId | null {
  const match = text.trim().match(/^#?(\d+)$/);
  return match && Number.isSafeInteger(Number(match[1])) ? Number(match[1]) : null;
}

/** Object selector supporting debounced name search and direct `#id` or `id` entry on Enter. */
export function ObjectPicker({ id, name, choice, onChange, none = "No object chosen.", disabled, ...aria }: PickerProps) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Found[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const seq = useRef(0);
  const chosen = choice.id;

  useEffect(() => {
    const q = query.trim();
    if (!q) return;
    const number = numberIn(q);
    const n = ++seq.current;
    const timer = setTimeout(() => {
      api.search(number === null ? q : `#${number}`).then(
        (found) => {
          if (n !== seq.current) return;
          setResults(found);
          setProblem(null);
        },
        (error) => {
          if (n === seq.current) setProblem(errorText(error));
        },
      );
    }, SEARCH_DELAY);
    return () => clearTimeout(timer);
  }, [query]);

  function choose(found: { id: ObjId; name: string }) {
    onChange({ kind: "obj", id: found.id, name: found.name });
    seq.current++;
    setQuery("");
    setResults(null);
    setProblem(null);
  }

  /** Selects an object by ID, using cached search results or looking up its name. */
  async function chooseNumber(number: ObjId) {
    const hit = results?.find((r) => r.id === number);
    if (hit) return choose(hit);
    const n = ++seq.current;
    try {
      const found = await lookUpName(number);
      if (n !== seq.current) return;
      if (found === null) setProblem(`There is no #${number}.`);
      else choose({ id: number, name: found });
    } catch (error) {
      if (n === seq.current) setProblem(errorText(error));
    }
  }

  return (
    <div className={styles.picker}>
      <p className={styles.choice}>
        {chosen === null ? (
          <span className="muted">{none}</span>
        ) : (
          <>
            <ObjChip id={chosen} name={choice.name} />
            {!disabled && (
              <button
                type="button"
                className="link"
                aria-label={`Clear ${name}`}
                onClick={() => onChange({ kind: "obj", id: null })}
              >
                clear
              </button>
            )}
          </>
        )}
      </p>
      <input
        {...aria}
        id={id}
        type="search"
        className="field"
        placeholder={chosen === null ? "Search, or #number" : "Search for another, or #number"}
        value={query}
        disabled={disabled}
        spellCheck={false}
        autoCapitalize="none"
        autoCorrect="off"
        onChange={(e) => {
          setQuery(e.target.value);
          setProblem(null);
          if (!e.target.value.trim()) {
            seq.current++;
            setResults(null);
          }
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault(); // Prevent form submission; select the entered ID or sole search match instead.
            const number = numberIn(query);
            if (number !== null) void chooseNumber(number);
            else if (results?.length === 1) choose(results[0]);
          } else if (e.key === "Escape" && query) {
            e.stopPropagation();
            seq.current++;
            setQuery("");
            setResults(null);
            setProblem(null);
          }
        }}
      />
      {results && query.trim() && (
        <ul className={styles.found} aria-label={`Objects found for ${name}`}>
          {results.length === 0 ? (
            <li className="muted">Nothing is called that.</li>
          ) : (
            results.map((r) => (
              <li key={r.id}>
                <button type="button" className="link" onClick={() => choose(r)}>
                  {r.name} <span className="muted">#{r.id}</span>
                </button>
                {r.location && <span className="muted"> in {r.location.name}</span>}
              </li>
            ))
          )}
        </ul>
      )}
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </div>
  );
}
