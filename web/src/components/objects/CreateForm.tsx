// Form for creating a new object from a prototype without writing a verb.
// Renders Name, placement (rooms always start nowhere), and typed fields for declared properties
// (folding `*_msg` properties into a collapsible Messages section); only changed fields are sent.
// Shows a note above Create listing non-`c`, non-`w` properties owned by other non-wizard players
// that remain theirs on copies.

import { Fragment, useEffect, useId, useMemo, useState, type FormEvent } from "react";
import {
  api,
  ApiError,
  errorText,
  type DeclaredField,
  type NewObject,
  type ObjectInfo,
  type ObjId,
  type PropInfo,
  type Prototype,
  type Where,
} from "../../moot";
import styles from "./CreateForm.module.css";
import { declaredProps } from "./DeclaredForm";
import { changes, draftsOf, isMessage, liveError, MessagesSection, TypedField, type Draft } from "./Fields";
import fieldStyles from "./Fields.module.css";

/** Declared properties rendered as fields (excludes `name`, which uses the form's Name input). */
export const formFields = (prototype: Prototype): DeclaredField[] =>
  prototype.declared.filter((f) => f.name !== "name");

/** Builds a `Prototype` summary from an `ObjectInfo` view, including declared properties and defaults. */
export function prototypeOf(info: ObjectInfo): Prototype {
  const description = info.props.find((p) => p.name === "description")?.value;
  const declared = declaredProps(info).map((p) => {
    const { type, description, default: start } = p.declared!;
    return { name: p.name, type, description, ...(start === undefined ? {} : { default: start }) };
  });
  return {
    id: info.id,
    name: info.name,
    description: typeof description === "string" ? description : "",
    declared,
    owner: info.owner,
    fertile: info.fertile,
    children: info.children.length,
    ...(info.room === undefined ? {} : { room: info.room }),
  };
}

/**
 * Returns prototype properties that stay owned by another player on created copies: properties
 * without `c` or `w` that are not owned by `viewer`. Wizard owners are filtered out in `KeptNote`.
 */
export function keptProps(props: readonly PropInfo[], viewer: ObjId): PropInfo[] {
  return props.filter((p) => !p.perms.includes("c") && !p.perms.includes("w") && p.owner.id !== viewer);
}

/** Returns prefix and suffix text around the property list for a single owner in `KeptNote`. */
export function keptLine(count: number, owner: string): [string, string] {
  return count === 1
    ? ["The value of ", ` stays ${owner}'s on your copy. Only ${owner} and wizards can change it.`]
    : ["The values of ", ` stay ${owner}'s on your copy. Only ${owner} and wizards can change them.`];
}

interface Props {
  prototype: Prototype;
  /** Properties that stay owned by another player on copies (from `keptProps`). */
  kept?: readonly PropInfo[];
  /** Called to return to the prototype view without creating an object. */
  onCancel: () => void;
  /** Called with the newly created object and its placement. */
  onCreated: (info: ObjectInfo, where: Where) => void;
  /** Called when creation fails with HTTP 429 so quota info can be refreshed. */
  onQuotaChanged?: () => void;
}

export function CreateForm({ prototype, kept = NONE, onCancel, onCreated, onQuotaChanged }: Props) {
  const id = useId();
  const fields = useMemo(() => formFields(prototype), [prototype]);
  const start = useMemo(() => draftsOf(fields.map((f) => ({ ...f, value: f.default }))), [fields]);
  const nameHelp =
    prototype.declared.find((f) => f.name === "name")?.description || "What everyone calls it, such as a brass lamp.";
  const [name, setName] = useState("");
  const [nameError, setNameError] = useState<string | null>(null);
  const [where, setWhere] = useState<Where>("inventory");
  const [drafts, setDrafts] = useState<Record<string, Draft>>(start);
  const [errors, setErrors] = useState<Record<string, string | null>>({});
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [messagesOpen, setMessagesOpen] = useState(false);
  const plain = fields.filter((f) => !isMessage(f.name));
  const messages = fields.filter((f) => isMessage(f.name));

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    const label = name.trim();
    const found = changes(fields, start, drafts);
    setNameError(label ? null : "Give it a name.");
    setErrors(found.errors);
    if (Object.keys(found.errors).some(isMessage)) setMessagesOpen(true); // Reveal invalid message fields.
    if (!label || Object.keys(found.errors).length > 0) {
      setProblem("Not made yet. Fix what is marked.");
      return;
    }
    const place: Where = prototype.room ? "nowhere" : where; // Rooms always start nowhere, matching @create from.
    const object: NewObject = { parent: prototype.id, name: label, where: place };
    if (Object.keys(found.values).length > 0) object.props = found.values;
    setBusy(true);
    setProblem(null);
    try {
      onCreated(await api.create(object), place);
    } catch (error) {
      if (error instanceof ApiError && error.status === 429) {
        setProblem(`Over your quota: ${error.message}`);
        onQuotaChanged?.();
      } else {
        setProblem(`Not made: ${errorText(error)}`);
      }
      setBusy(false);
    }
  }

  function field(f: DeclaredField) {
    return (
      <TypedField
        key={f.name}
        id={`${id}-${f.name}`}
        name={f.name}
        type={f.type}
        description={f.description}
        draft={drafts[f.name]}
        error={errors[f.name]}
        disabled={busy}
        onChange={(draft) => {
          setDrafts((all) => ({ ...all, [f.name]: draft }));
          setErrors((all) => ({ ...all, [f.name]: liveError(f.type, draft) }));
        }}
      />
    );
  }

  return (
    <form className={styles.form} aria-label={`New ${prototype.name}`} onSubmit={submit} noValidate>
      <header className={styles.head}>
        <button type="button" className="link" onClick={onCancel}>
          Back to {prototype.name}
        </button>
        <h2>New {prototype.name}</h2>
        {prototype.description && <p className="muted">{prototype.description}</p>}
      </header>

      <div className={fieldStyles.field}>
        <div className={fieldStyles.head}>
          <label htmlFor={`${id}-name`} className={styles.label}>
            Name
          </label>
        </div>
        <p id={`${id}-name-help`} className={fieldStyles.help}>
          {nameHelp}
        </p>
        <input
          id={`${id}-name`}
          className="field"
          value={name}
          autoFocus
          required
          maxLength={100}
          aria-describedby={`${id}-name-help`}
          aria-invalid={nameError ? true : undefined}
          onChange={(e) => {
            setName(e.target.value);
            if (e.target.value.trim()) setNameError(null);
          }}
        />
        {nameError && (
          <p className={fieldStyles.error} role="alert">
            {nameError}
          </p>
        )}
      </div>

      {prototype.room ? (
        // Rooms start nowhere until an exit links to them, matching `@create from`.
        <div className={styles.where}>
          <p className={styles.label}>Where</p>
          <p className="muted">Nowhere. A room starts nowhere, until an exit leads to it.</p>
        </div>
      ) : (
        <fieldset className={styles.where}>
          <legend className={styles.label}>Where</legend>
          <label>
            <input
              type="radio"
              name={`${id}-where`}
              value="inventory"
              checked={where === "inventory"}
              onChange={() => setWhere("inventory")}
            />
            In your inventory
          </label>
          <label>
            <input
              type="radio"
              name={`${id}-where`}
              value="here"
              checked={where === "here"}
              onChange={() => setWhere("here")}
            />
            Here, in this room
          </label>
          <label>
            <input
              type="radio"
              name={`${id}-where`}
              value="nowhere"
              checked={where === "nowhere"}
              onChange={() => setWhere("nowhere")}
            />
            Nowhere, like an exit
          </label>
        </fieldset>
      )}

      {fields.length > 0 && (
        <div className={fieldStyles.fields}>
          {plain.map(field)}
          {messages.length > 0 && (
            <MessagesSection count={messages.length} open={messagesOpen} onToggle={() => setMessagesOpen((o) => !o)}>
              {messages.map(field)}
            </MessagesSection>
          )}
        </div>
      )}

      <KeptNote kept={kept} />
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
      <span className={styles.buttons}>
        <button type="submit" className={`button primary${busy ? " busy" : ""}`} disabled={busy}>
          Create
        </button>
        <button type="button" className="button" onClick={onCancel}>
          Cancel
        </button>
      </span>
    </form>
  );
}

const NONE: readonly PropInfo[] = [];

/**
 * Lists properties in `kept` grouped by non-wizard owner so the builder knows which values
 * remain read-only on the copy. Failed owner lookups are still included safely.
 */
function KeptNote({ kept }: { kept: readonly PropInfo[] }) {
  const [wizards, setWizards] = useState<ReadonlyMap<ObjId, boolean>>(() => new Map());
  const owners = useMemo(() => {
    const found = new Map<ObjId, { name: string; props: string[] }>();
    for (const p of kept) {
      const owner = found.get(p.owner.id) ?? { name: p.owner.name, props: [] };
      owner.props.push(p.name);
      found.set(p.owner.id, owner);
    }
    return found;
  }, [kept]);

  useEffect(() => {
    let cancelled = false;
    for (const id of owners.keys()) {
      api.object(id).then(
        (info) => !cancelled && setWizards((was) => new Map(was).set(id, info.wizard)),
        () => !cancelled && setWizards((was) => new Map(was).set(id, false)), // Assume non-wizard on fetch failure.
      );
    }
    return () => {
      cancelled = true;
    };
  }, [owners]);

  const shown = [...owners]
    .filter(([id]) => wizards.get(id) === false)
    .sort(([, a], [, b]) => a.name.localeCompare(b.name));
  if (shown.length === 0) return null;
  return (
    <div className={styles.kept} role="note">
      {shown.map(([id, { name, props }]) => {
        const names = [...props].sort();
        const [before, after] = keptLine(names.length, name);
        return (
          <p key={id}>
            {before}
            <CodeList names={names} />
            {after}
          </p>
        );
      })}
    </div>
  );
}

/** Renders property names as inline code joined with commas and "and". */
function CodeList({ names }: { names: readonly string[] }) {
  return (
    <>
      {names.map((name, i) => (
        <Fragment key={name}>
          {i === 0 ? "" : i === names.length - 1 ? " and " : ", "}
          <code>{name}</code>
        </Fragment>
      ))}
    </>
  );
}
