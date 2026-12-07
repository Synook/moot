// Reusable object-inspector editors for exits, features, lock keys, parent changes,
// and ownership transfer.

import { useEffect, useId, useState, type FormEvent } from "react";
import { api, errorText, isObjValue, objValue, type ObjectInfo, type ObjId, type Value } from "../../moot";
import { useObjectName } from "../../names";
import { ChipRow } from "../common/ChipRow";
import { ObjectPicker, type Draft } from "./Fields";
import { IconButton } from "../common/icons";
import { ObjChip } from "./ObjChip";
import styles from "./ObjectBrowser.module.css";

/** Property names for object lock keys and player feature lists. */
export const KEY = "key";
export const FEATURES = "features";
/** Room exit-list property (wizard-owned; updated via exit connections rather than direct writes). */
export const EXITS = "exits";
/** Helper text shown under a room's read-only `exits` property row. */
export const EXITS_HINT = "Change these with each exit's From";
/** Maximum number of player features searched by the server for commands. */
export const MAX_FEATURES = 20;

type ObjChoice = Extract<Draft, { kind: "obj" }>;
const NO_CHOICE: ObjChoice = { kind: "obj", id: null };

/** Extracts deduplicated object IDs from a single object reference or list value. */
export function objectsIn(value: Value | undefined): ObjId[] {
  if (isObjValue(value)) return [value.__obj__];
  if (!Array.isArray(value)) return [];
  return [...new Set(value.flatMap((v) => (isObjValue(v) ? [v.__obj__] : [])))];
}

/** Encodes key IDs for the `key` property: `null` if empty, one ref, or a list of refs. */
export function keyValue(ids: readonly ObjId[]): Value {
  if (ids.length === 0) return null;
  return ids.length === 1 ? objValue(ids[0]) : ids.map(objValue);
}

/** Icon button that removes an object chip from a list (for example, "Remove #12 a brass key from the keys"). */
function RemoveButton({
  id,
  from,
  onRemove,
  disabled,
}: {
  id: ObjId;
  from: string;
  onRemove: () => void;
  disabled?: boolean;
}) {
  const name = useObjectName(id);
  return (
    <IconButton
      icon="close"
      disabled={disabled}
      label={`Remove #${id}${name ? ` ${name}` : ""} from ${from}`}
      title={`Remove it from ${from}`}
      onClick={onRemove}
    />
  );
}

/** List item pairing an `ObjChip` with a `RemoveButton`. */
export function Removable(props: { id: ObjId; from: string; onRemove: () => void; disabled?: boolean }) {
  return (
    <li>
      <ObjChip id={props.id} />
      <RemoveButton {...props} />
    </li>
  );
}

/** Inline display and editor for an object's `key` lock property (owner or wizard). */
export function LockLine({ info, onChanged }: { info: ObjectInfo; onChanged: () => void }) {
  const id = useId();
  const prop = info.props.find((p) => p.name === KEY);
  const keys = objectsIn(prop?.value);
  const [editing, setEditing] = useState(false);
  const [chosen, setChosen] = useState<ObjId[]>(keys);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function write(next: ObjId[]) {
    setBusy(true);
    setProblem(null);
    try {
      await api.setProp(info.id, KEY, keyValue(next));
      setEditing(false);
      onChanged();
    } catch (error) {
      setProblem(`Not changed: ${errorText(error)}`);
    } finally {
      setBusy(false);
    }
  }

  function open() {
    setChosen(keys);
    setProblem(null);
    setEditing(true);
  }

  function add(choice: Draft) {
    if (choice.kind !== "obj" || choice.id === null) return;
    const key = choice.id;
    setChosen((now) => (now.includes(key) ? now : [...now, key]));
  }

  return (
    <>
      <span className={styles.leads}>
        {keys.length === 0 ? (
          <span className="muted">none</span>
        ) : (
          <ChipRow items={keys} label={`Keys of ${info.name}`}>
            {(key) => (
              <li key={key}>
                <ObjChip id={key} />
              </li>
            )}
          </ChipRow>
        )}
        {!editing && (
          <button
            type="button"
            className="link"
            onClick={open}
            aria-label={`Change the lock of ${info.name}`}
            title="Choose what gets past its lock"
          >
            change
          </button>
        )}
        {!editing && keys.length > 0 && (
          <button
            type="button"
            className="link"
            disabled={busy}
            onClick={() => void write([])}
            aria-label={`Clear the lock of ${info.name}`}
            title="Take the lock away"
          >
            clear
          </button>
        )}
      </span>
      {editing && (
        <form
          className={styles.addForm}
          aria-label={`The lock of ${info.name}`}
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            void write(chosen);
          }}
        >
          <p className={styles.formHint}>
            Whoever carries or is one of these gets past the lock. So do you and wizards. With none, it is not
            locked.
          </p>
          {chosen.length === 0 ? (
            <p className="muted">No keys, so it is not locked.</p>
          ) : (
            <ChipRow items={chosen} label="Keys chosen">
              {(key) => (
                <Removable
                  key={key}
                  id={key}
                  from="the keys"
                  onRemove={() => setChosen((now) => now.filter((k) => k !== key))}
                />
              )}
            </ChipRow>
          )}
          <div className={styles.moveInto}>
            <label htmlFor={`${id}-key`}>Add a key</label>
            <ObjectPicker id={`${id}-key`} name="a key" choice={NO_CHOICE} onChange={add} />
          </div>
          <span className={styles.formButtons}>
            <button type="submit" className="button primary" disabled={busy}>
              Save
            </button>
            <button type="button" className="button" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </span>
          {problem && (
            <p className="problem" role="alert">
              {problem}
            </p>
          )}
        </form>
      )}
      {!editing && problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </>
  );
}

/**
 * Returns a reason `player` cannot add `thing` as a feature (matching `@add-feature`), or `null`
 * if allowed. Features must be things (not players or rooms) that are owned by the player,
 * fertile, or flagged `feature = true` (wizards bypass ownership checks).
 */
export function featureProblem(thing: ObjectInfo, player: ObjectInfo): string | null {
  const label = `${thing.name} #${thing.id}`;
  const kinds = thing.kinds ?? [];
  if (kinds.includes("player") || kinds.includes("room")) {
    return `${label.charAt(0).toUpperCase()}${label.slice(1)} can't be a feature. A feature is a thing.`;
  }
  const flagged = thing.props.find((p) => p.name === "feature")?.value === true;
  if (player.wizard || thing.owner.id === player.id || thing.fertile || flagged) return null;
  return (
    `${player.name} can't have ${label} as a feature. It isn't theirs or fertile, ` +
    "and its owner hasn't made it a feature."
  );
}

/**
 * Loads exit `id`'s `destination` property (`ObjId` for a room, `null` for unconnected, or
 * `undefined` while loading or unreadable). Re-fetches whenever `shown` (the room snapshot) updates.
 */
function useDestination(id: ObjId, shown: unknown): ObjId | null | undefined {
  const [leads, setLeads] = useState<ObjId | null | undefined>(undefined);
  useEffect(() => {
    let current = true;
    api.prop(id, "destination").then(
      (prop) => {
        if (!current) return;
        const value = prop.readable ? prop.value : undefined;
        setLeads(isObjValue(value) ? value.__obj__ : value === null ? null : undefined);
      },
      () => current && setLeads(undefined),
    );
    return () => {
      current = false;
    };
  }, [id, shown]);
  return leads;
}

/**
 * Single room exit row: exit chip, destination arrow/chip (or "nowhere yet"), and optional remove
 * button for owners/wizards. Screen readers hear "leads to" / "leads nowhere yet" instead of the arrow.
 */
function ExitLine({
  id,
  shown,
  onRemove,
  disabled,
}: {
  id: ObjId;
  shown: unknown;
  /** Remove handler (omitted when the viewer cannot edit the room's exits). */
  onRemove?: () => void;
  disabled?: boolean;
}) {
  const to = useDestination(id, shown);
  return (
    <li className={styles.exitLine}>
      <span className={styles.exitWay}>
        <ObjChip id={id} />
        {to !== undefined && (
          <span className={styles.exitTo}>
            <span className={styles.arrow} aria-hidden="true">→</span>
            {to === null ? (
              <span className="muted"><span className="visually-hidden">leads </span>nowhere yet</span>
            ) : (
              <>
                <span className="visually-hidden">leads to </span>
                <ObjChip id={to} />
              </>
            )}
          </span>
        )}
      </span>
      {onRemove && <RemoveButton id={id} from="the exits" disabled={disabled} onRemove={onRemove} />}
    </li>
  );
}

/**
 * Room exits section showing each exit and its destination, with add/remove controls using
 * `api.connect` (`POST .../connect`) for owners and wizards. Collapses after 12 items via `ChipRow`.
 */
export function ExitsSection({
  info,
  canChange,
  onChanged,
}: {
  info: ObjectInfo;
  canChange: boolean;
  onChanged: () => void;
}) {
  const id = useId();
  const ways = objectsIn(info.props.find((p) => p.name === EXITS)?.value);
  const [adding, setAdding] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  /** Connects exit `way` from room `from` (`null` to disconnect), prefixing errors with `failed`. */
  async function connect(way: ObjId, from: ObjId | null, failed: string) {
    setBusy(true);
    setProblem(null);
    try {
      await api.connect(way, { from });
      setAdding(false);
      onChanged();
    } catch (error) {
      setProblem(`${failed}: ${errorText(error)}`);
    } finally {
      setBusy(false);
    }
  }

  function add(choice: Draft) {
    if (choice.kind !== "obj" || choice.id === null) return;
    if (ways.includes(choice.id)) {
      setProblem(`#${choice.id} leads out of ${info.name} already.`);
      return;
    }
    void connect(choice.id, info.id, "Not added");
  }

  return (
    <section aria-labelledby={`${id}-heading`} data-section="exits">
      <h3 id={`${id}-heading`} className={styles.sectionHead} tabIndex={-1}>
        Exits
      </h3>
      <p className={styles.formHint}>The exits of {info.name} and where each leads.</p>
      {ways.length === 0 ? (
        <p className="muted">None.</p>
      ) : (
        <ChipRow items={ways} label={`Exits of ${info.name}`} lines>
          {(way) => (
            <ExitLine
              key={way}
              id={way}
              shown={info}
              disabled={busy}
              onRemove={canChange ? () => void connect(way, null, "Not removed") : undefined}
            />
          )}
        </ChipRow>
      )}
      {canChange &&
        (adding ? (
          <div className={styles.addForm}>
            <div className={styles.moveInto}>
              <label htmlFor={`${id}-add`}>Add an exit</label>
              <ObjectPicker id={`${id}-add`} name="an exit" choice={NO_CHOICE} onChange={add} disabled={busy} />
            </div>
            <span className={styles.formButtons}>
              <button type="button" className="button" onClick={() => setAdding(false)}>
                Done
              </button>
            </span>
          </div>
        ) : (
          <button
            type="button"
            className="button"
            onClick={() => {
              setProblem(null);
              setAdding(true);
            }}
          >
            Add exit…
          </button>
        ))}
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </section>
  );
}

/** Player features section displaying feature chips with add/remove controls. */
export function FeaturesSection({
  info,
  viewer,
  onChanged,
}: {
  info: ObjectInfo;
  viewer: ObjId;
  onChanged: () => void;
}) {
  const id = useId();
  const prop = info.props.find((p) => p.name === FEATURES);
  const held = objectsIn(prop?.value);
  const [adding, setAdding] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const own = info.id === viewer;

  async function write(next: ObjId[]) {
    setBusy(true);
    setProblem(null);
    try {
      await api.setProp(info.id, FEATURES, next.map(objValue));
      setAdding(false);
      onChanged();
    } catch (error) {
      setProblem(`Not changed: ${errorText(error)}`);
    } finally {
      setBusy(false);
    }
  }

  async function add(choice: Draft) {
    if (choice.kind !== "obj" || choice.id === null) return;
    const thing = choice.id;
    setProblem(null);
    if (held.includes(thing)) {
      setProblem(`#${thing} is a feature already.`);
      return;
    }
    if (held.length >= MAX_FEATURES) {
      setProblem(`At most ${MAX_FEATURES} features count. Remove one first.`);
      return;
    }
    try {
      const wrong = featureProblem(await api.object(thing), info);
      if (wrong) {
        setProblem(wrong);
        return;
      }
    } catch (error) {
      setProblem(`Not added: ${errorText(error)}`);
      return;
    }
    await write([...held, thing]);
  }

  return (
    <section aria-labelledby={`${id}-heading`} data-section="features">
      <h3 id={`${id}-heading`} className={styles.sectionHead} tabIndex={-1}>
        Features
      </h3>
      <p className={styles.formHint}>
        {own ? "Things whose commands you have" : `Things whose commands ${info.name} has`} wherever{" "}
        {own ? "you are" : "they are"}. <code>@add-feature</code> adds one.
      </p>
      {held.length === 0 ? (
        <p className="muted">None.</p>
      ) : (
        <ChipRow items={held} label={`Features of ${info.name}`}>
          {(thing) => (
            <Removable
              key={thing}
              id={thing}
              from="the features"
              disabled={busy}
              onRemove={() => void write(held.filter((f) => f !== thing))}
            />
          )}
        </ChipRow>
      )}
      {adding ? (
        <div className={styles.addForm}>
          <div className={styles.moveInto}>
            <label htmlFor={`${id}-add`}>Add a feature</label>
            <ObjectPicker id={`${id}-add`} name="a feature" choice={NO_CHOICE} onChange={(d) => void add(d)} />
          </div>
          <span className={styles.formButtons}>
            <button type="button" className="button" onClick={() => setAdding(false)}>
              Done
            </button>
          </span>
        </div>
      ) : (
        <button type="button" className="button" onClick={() => setAdding(true)}>
          Add a feature…
        </button>
      )}
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </section>
  );
}

/** Inline form for changing an object's parent via `api.chparent`. */
export function ParentForm({
  info,
  onChanged,
  onCancel,
}: {
  info: ObjectInfo;
  onChanged: (now: ObjectInfo) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [choice, setChoice] = useState<ObjChoice>(NO_CHOICE);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function change(e: FormEvent) {
    e.preventDefault();
    if (choice.id === null) {
      setProblem("Choose its new parent by its name or #number.");
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      onChanged(await api.chparent(info.id, choice.id));
    } catch (error) {
      setProblem(`Not changed: ${errorText(error)}`);
      setBusy(false);
    }
  }

  return (
    <form
      className={styles.moveForm}
      aria-label={`Change the parent of ${info.name}`}
      onSubmit={(e) => void change(e)}
    >
      <p className={styles.formHint}>
        It is made from {info.parent ? `${info.parent.name} (#${info.parent.id})` : "nothing"} now. It keeps what
        its old parents gave it that the new one doesn&rsquo;t.
      </p>
      <div className={styles.moveInto}>
        <label htmlFor={`${id}-parent`}>New parent</label>
        <ObjectPicker
          id={`${id}-parent`}
          name="the new parent"
          choice={choice}
          onChange={(d) => d.kind === "obj" && setChoice(d)}
        />
      </div>
      <span className={styles.formButtons}>
        <button type="submit" className="button primary" disabled={busy}>
          Change parent
        </button>
        <button type="button" className="button" onClick={onCancel}>
          Cancel
        </button>
      </span>
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </form>
  );
}

/** Validation error shown when submitting `OwnerForm` without selecting an owner. */
export const CHOOSE_OWNER = "Choose its new owner by their name or #number.";

/**
 * Wizard-only inline form for transferring object ownership (`PUT .../owner`, matching `@chown`),
 * with an optional checkbox to also transfer owned contents.
 */
export function OwnerForm({
  info,
  onGiven,
  onCancel,
}: {
  info: ObjectInfo;
  onGiven: (now: ObjectInfo) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [choice, setChoice] = useState<ObjChoice>(NO_CHOICE);
  const [contents, setContents] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function give(e: FormEvent) {
    e.preventDefault();
    if (choice.id === null) {
      setProblem(CHOOSE_OWNER);
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      onGiven(await api.chown(info.id, choice.id, contents));
    } catch (error) {
      setProblem(`Not given: ${errorText(error)}`);
      setBusy(false);
    }
  }

  return (
    <form className={styles.moveForm} aria-label={`Give ${info.name} to someone else`} onSubmit={(e) => void give(e)}>
      <p className={styles.formHint}>
        {info.owner.name} (#{info.owner.id}) owns it now. The new owner also gets what on it was the old
        owner&rsquo;s, so it works for them as before.
      </p>
      <div className={styles.moveInto}>
        <label htmlFor={`${id}-owner`}>New owner</label>
        <ObjectPicker
          id={`${id}-owner`}
          name="the new owner"
          choice={choice}
          onChange={(d) => d.kind === "obj" && setChoice(d)}
        />
      </div>
      <label className={styles.flag} title="Also what it holds that its owner owns, except players and what they carry">
        <input type="checkbox" checked={contents} onChange={(e) => setContents(e.target.checked)} />
        with its things
      </label>
      <span className={styles.formButtons}>
        <button type="submit" className="button primary" disabled={busy}>
          Give
        </button>
        <button type="button" className="button" onClick={onCancel}>
          Cancel
        </button>
      </span>
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </form>
  );
}
