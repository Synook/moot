// Checkbox editor and inline label for property (`r`, `w`, `c`) and verb (`r`, `x`) permissions.

import { useState } from "react";
import { api, errorText, noSuchRoute, type ObjId, type Verb } from "../../moot";
import styles from "./Fields.module.css";

/**
 * Updates permissions on a verb defined on `object` via PATCH (preserving version history).
 * Falls back to `api.saveVerb` with existing source and commands if the server lacks PATCH.
 */
export async function saveVerbPerms(
  object: ObjId,
  verb: string,
  perms: string,
  commands: readonly string[] = [],
): Promise<Verb> {
  try {
    return await api.setVerb(object, verb, { perms });
  } catch (error) {
    if (!noSuchRoute(error)) throw error;
  }
  const current = await api.verb(object, verb);
  const result = await api.saveVerb(object, verb, {
    source: current.source,
    commands: current.commands ?? [...commands],
    perms,
  });
  if (result.saved === false) throw new Error("the server would not save the verb as it is.");
  return api.verb(object, verb);
}

export type PermsKind = "prop" | "verb";

/** Permission flags and descriptions in canonical display order. */
export const PERMS_LETTERS: Record<PermsKind, readonly (readonly [letter: string, meaning: string])[]> = {
  prop: [
    ["r", "anyone may read it"],
    ["w", "anyone may change it"],
    ["c", "on each child, the child's owner owns it"],
  ],
  verb: [
    ["r", "anyone may read its source"],
    ["x", "any verb may call it"],
  ],
};

/** Rebuilds a permission string in canonical order while preserving unknown flags. */
export function permsWith(perms: string, kind: PermsKind, chosen: ReadonlySet<string>): string {
  const letters = PERMS_LETTERS[kind].map(([l]) => l);
  const others = [...perms].filter((l) => !letters.includes(l));
  return letters.filter((l) => chosen.has(l)).join("") + others.join("");
}

interface Props {
  kind: PermsKind;
  /** Name of the property or verb being edited, used in the legend. */
  subject: string;
  perms: string;
  /** Saves updated permissions; rejections display an error and keep the editor open. */
  onSave: (perms: string) => Promise<void>;
  onClose: () => void;
}

export function PermsEditor({ kind, subject, perms, onSave, onClose }: Props) {
  const [chosen, setChosen] = useState<ReadonlySet<string>>(() => new Set(perms));
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const next = permsWith(perms, kind, chosen);

  async function save() {
    setBusy(true);
    setProblem(null);
    try {
      await onSave(next);
      onClose();
    } catch (error) {
      setProblem(`Not saved: ${errorText(error)}`);
      setBusy(false);
    }
  }

  return (
    <fieldset className={styles.perms}>
      <legend>Perms of {subject}</legend>
      {PERMS_LETTERS[kind].map(([letter, meaning]) => (
        <label key={letter}>
          <input
            type="checkbox"
            checked={chosen.has(letter)}
            onChange={(e) => {
              const set = new Set(chosen);
              if (e.target.checked) set.add(letter);
              else set.delete(letter);
              setChosen(set);
            }}
          />
          <code>{letter}</code> <span className="muted">{meaning}</span>
        </label>
      ))}
      <span className={styles.permsButtons}>
        <button type="button" className="button primary" disabled={busy || next === perms} onClick={() => void save()}>
          Save perms
        </button>
        <button type="button" className="button" onClick={onClose}>
          Cancel
        </button>
      </span>
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </fieldset>
  );
}

/** Renders permissions as plain text/code, or as a button toggling `PermsEditor` when `canChange`. */
export function PermsLabel({
  subject,
  perms,
  canChange,
  open,
  onToggle,
  plain = false,
}: {
  subject: string;
  perms: string;
  canChange: boolean;
  open?: boolean;
  onToggle?: () => void;
  /** Renders flags as plain text instead of `<code>` (used inline in verb rows). */
  plain?: boolean;
}) {
  const letters = plain ? <>{perms || "-"}</> : <code>{perms || "-"}</code>;
  if (!canChange) return letters;
  return (
    <button
      type="button"
      className="link"
      aria-label={`Change perms of ${subject}`}
      aria-expanded={open ?? false}
      title="Change who can read, change and call it"
      onClick={onToggle}
    >
      {letters}
    </button>
  );
}
