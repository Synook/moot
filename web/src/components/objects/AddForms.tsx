// Inline forms for adding new properties and verbs to an object.

import { useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { isKeyword, keywordInstead, keywordVerbProblem } from "../../keywords";
import { api, errorText, type ObjectInfo, type ObjId } from "../../moot";
import { CollectionRows, type RowProblem } from "./CollectionEditor";
import { isMessage, MESSAGE_NAME_HINT, ObjectPicker } from "./Fields";
import type { VerbRequest } from "./ObjectBrowser";
import styles from "./ObjectBrowser.module.css";
import { valueOfDraft, type ValueDraft } from "./ValueEditor";

/** Type option for a new property, pairing its label with an initial value draft. */
interface NewValue {
  id: "string" | "number" | "boolean" | "list" | "dict" | "obj" | "json";
  label: string;
  draft: ValueDraft;
}

/** Property type options offered by AddProp (defaults to Text; all kinds serialize to JSON on submit). */
export const NEW_VALUES: readonly NewValue[] = [
  { id: "string", label: "Text", draft: { kind: "string", text: "" } },
  { id: "number", label: "Number", draft: { kind: "number", text: "0" } },
  { id: "boolean", label: "True or false", draft: { kind: "boolean", checked: false } },
  { id: "list", label: "List", draft: { kind: "list", rows: [] } },
  { id: "dict", label: "Dict", draft: { kind: "dict", rows: [] } },
  { id: "obj", label: "Object", draft: { kind: "obj", id: null } },
  { id: "json", label: "JSON", draft: { kind: "json", text: '""' } },
];

/** Validation error shown when a property or verb name is empty (shared with DeclarationsEditor). */
export const NO_NAME = "It has no name.";

/** Default permissions for a new property (matches `@property` and core defaults). */
export const NEW_PROP_PERMS = "rc";
/** Help text explaining the `c` permission bit below the perms input. */
export const PERMS_C_HINT = "With c, whoever owns an object made from this one can change the value on it.";

/**
 * Inline form for adding a property with a name, typed value control, and permissions.
 * Rejects empty names in place and shows a hint when the name ends in `_msg`.
 */
export function AddProp({ objectId, onAdded }: { objectId: ObjId; onAdded: (name: string) => void }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [value, setValue] = useState<NewValue>(NEW_VALUES[0]);
  const [perms, setPerms] = useState(NEW_PROP_PERMS);
  const [error, setError] = useState<string | null>(null);
  const [rowProblems, setRowProblems] = useState<Record<number, RowProblem>>({});
  const [nameMissing, setNameMissing] = useState(false); // Tracks whether `error` applies to the name field.
  const [busy, setBusy] = useState(false);
  const nameField = useRef<HTMLInputElement>(null);

  if (!open) {
    return (
      <button type="button" className="button" onClick={() => setOpen(true)}>
        Add property
      </button>
    );
  }

  async function add(e?: FormEvent) {
    e?.preventDefault();
    if (!name.trim()) {
      setError(NO_NAME);
      setNameMissing(true);
      nameField.current?.focus();
      return;
    }
    setNameMissing(false);
    const parsed = valueOfDraft(value.draft);
    setRowProblems("rows" in parsed ? parsed.rows : {});
    if ("error" in parsed) {
      setError(parsed.error);
      return;
    }
    setBusy(true);
    try {
      await api.addProp(objectId, { name: name.trim(), value: parsed.value, perms: perms.trim() });
      setOpen(false);
      setName("");
      setValue(NEW_VALUES[0]);
      setError(null);
      onAdded(name.trim());
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  /** Updates the current draft while clearing stale value validation errors. */
  const setDraft = (draft: ValueDraft) => {
    setValue({ ...value, draft });
    if (!nameMissing) setError(null);
    setRowProblems({});
  };
  const valueId = `${id}-value`;
  const draft = value.draft;
  let control: ReactNode;
  switch (draft.kind) {
    case "string":
      control = (
        <input
          id={valueId}
          className="field"
          value={draft.text}
          onChange={(e) => setDraft({ kind: "string", text: e.target.value })}
        />
      );
      break;
    case "number":
      control = (
        <input
          id={valueId}
          className={`field ${styles.numberField}`}
          type="number"
          step="any"
          inputMode="decimal"
          value={draft.text}
          onChange={(e) => setDraft({ kind: "number", text: e.target.value })}
        />
      );
      break;
    case "boolean":
      control = (
        <span className={styles.newCheck}>
          <input
            id={valueId}
            type="checkbox"
            checked={draft.checked}
            onChange={(e) => setDraft({ kind: "boolean", checked: e.target.checked })}
          />
          <code aria-hidden="true">{String(draft.checked)}</code>
        </span>
      );
      break;
    case "list":
    case "dict":
      control = (
        <CollectionRows
          id={valueId}
          name="the new property"
          kind={draft.kind}
          rows={draft.rows}
          problems={rowProblems}
          onChange={(rows) => setDraft({ kind: draft.kind, rows })}
          onSubmit={() => void add()}
        />
      );
      break;
    case "obj":
      control = (
        <ObjectPicker
          id={valueId}
          name="the new property's value"
          choice={draft}
          none="No object chosen. Its value is null."
          onChange={(d) => d.kind === "obj" && setDraft(d)}
        />
      );
      break;
    default:
      control = (
        <input
          id={valueId}
          className="field mono"
          value={"text" in draft ? draft.text : ""}
          spellCheck={false}
          autoCapitalize="none"
          autoCorrect="off"
          onChange={(e) => setDraft({ kind: "json", text: e.target.value })}
        />
      );
  }

  return (
    <form className={styles.addForm} onSubmit={add} aria-label="Add a property" noValidate>
      <label>
        Property name
        <input
          ref={nameField}
          className="field mono"
          value={name}
          required
          autoFocus
          spellCheck={false}
          aria-invalid={nameMissing || undefined}
          aria-describedby={
            [nameMissing ? `${id}-problem` : "", isMessage(name.trim()) ? `${id}-message` : ""].join(" ").trim() ||
            undefined
          }
          onChange={(e) => {
            setName(e.target.value);
            if (nameMissing && e.target.value.trim()) {
              setNameMissing(false);
              setError(null);
            }
          }}
        />
      </label>
      {isMessage(name.trim()) && (
        <p id={`${id}-message`} className={styles.formHint}>
          {MESSAGE_NAME_HINT}
        </p>
      )}
      <label>
        Type
        <select
          className={`field ${styles.typeField}`}
          value={value.id}
          onChange={(e) => {
            setValue(NEW_VALUES.find((v) => v.id === e.target.value) ?? NEW_VALUES[0]);
            if (!nameMissing) setError(null);
            setRowProblems({});
          }}
        >
          {NEW_VALUES.map((v) => (
            <option key={v.id} value={v.id}>
              {v.label}
            </option>
          ))}
        </select>
      </label>
      {/* Collection editors and ObjectPicker label their own controls; other kinds use the label below. */}
      <div className={styles.newValue}>
        {value.draft.kind === "list" || value.draft.kind === "dict" ? (
          <span className={styles.valueLabel}>Value</span>
        ) : (
          <label htmlFor={valueId}>{value.id === "json" ? "Value (JSON)" : "Value"}</label>
        )}
        {control}
      </div>
      <label>
        Perms
        <input
          className={`field mono ${styles.permsField}`}
          value={perms}
          pattern="[rwc]*"
          title="Letters of rwc: r readable, w writable by anyone, c owned by each child's owner"
          aria-describedby={`${id}-c`}
          onChange={(e) => setPerms(e.target.value)}
        />
      </label>
      <p id={`${id}-c`} className={styles.formHint}>
        {PERMS_C_HINT}
      </p>
      <span className={styles.formButtons}>
        <button type="submit" className="button primary" disabled={busy}>
          Add
        </button>
        <button
          type="button"
          className="button"
          onClick={() => {
            setOpen(false);
            setError(null);
            setNameMissing(false);
          }}
        >
          Cancel
        </button>
      </span>
      {error && (
        <p id={`${id}-problem`} className="problem" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}

/**
 * Inline form for adding a verb and opening it in the editor.
 * Entering a readable inherited verb name creates an override via `api.overrideVerb` first.
 */
export function AddVerb({
  info,
  onOpenVerb,
  onSaved,
}: {
  info: ObjectInfo;
  onOpenVerb: (request: VerbRequest) => void;
  onSaved: () => void;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [nameMissing, setNameMissing] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const nameField = useRef<HTMLInputElement>(null);
  // Python keywords cannot be verb names; warn while typing and offer a non-keyword alternative.
  const keyword = isKeyword(name.trim()) ? name.trim() : null;
  const instead = keyword ? keywordInstead(keyword) : null;

  if (!open) {
    return (
      <button type="button" className="button" onClick={() => setOpen(true)}>
        Add verb
      </button>
    );
  }

  async function add(e: FormEvent | null, verb = name.trim(), commands?: readonly string[]) {
    e?.preventDefault();
    if (!verb) {
      setNameMissing(true);
      nameField.current?.focus();
      return;
    }
    if (isKeyword(verb)) {
      nameField.current?.focus(); // Error message is already rendered below the field.
      return;
    }
    const exists = info.verbs.some((v) => v.name === verb && v.defined_on === info.id);
    // Readable inherited verbs are overridden via `api.overrideVerb`; unreadable ones start from
    // a blank template so the user does not see code they cannot read.
    const inherited = !exists && info.verbs.some((v) => v.name === verb && v.readable);
    if (inherited) {
      setProblem(null);
      try {
        await api.overrideVerb(info.id, verb);
      } catch (error) {
        setProblem(`Not added: ${errorText(error)}`);
        return;
      }
      onSaved();
    }
    const isNew = !exists && !inherited;
    onOpenVerb({ object: info.id, verb, isNew, ...(isNew && commands ? { commands } : {}) });
    setOpen(false);
    setName("");
    setNameMissing(false);
  }

  return (
    <form className={styles.addForm} onSubmit={(e) => void add(e)} aria-label="Add a verb" noValidate>
      <label>
        Verb name
        <input
          ref={nameField}
          className="field mono"
          value={name}
          required
          autoFocus
          spellCheck={false}
          aria-invalid={nameMissing || keyword !== null || undefined}
          aria-describedby={nameMissing ? `${id}-problem` : keyword ? `${id}-keyword` : undefined}
          onChange={(e) => {
            setName(e.target.value);
            if (e.target.value.trim()) setNameMissing(false);
          }}
        />
      </label>
      {keyword && instead && (
        <div className={styles.keywordName}>
          <p id={`${id}-keyword`} className="problem" role="alert">
            {keywordVerbProblem(keyword)}
          </p>
          <button
            type="button"
            className="button"
            title={`Open ${instead.verb} in the editor, with the command ${instead.command}`}
            onClick={() => void add(null, instead.verb, [instead.command])}
          >
            Use {instead.verb}
          </button>
        </div>
      )}
      <span className={styles.formButtons}>
        <button type="submit" className="button primary">
          Open in the editor
        </button>
        <button
          type="button"
          className="button"
          onClick={() => {
            setOpen(false);
            setNameMissing(false);
          }}
        >
          Cancel
        </button>
      </span>
      {nameMissing && (
        <p id={`${id}-problem`} className="problem" role="alert">
          {NO_NAME}
        </p>
      )}
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </form>
  );
}
