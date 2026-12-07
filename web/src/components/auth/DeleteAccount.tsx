// Account deletion modal shared by AccountMenu (self-deletion, with optional
// password confirmation) and AdminPane (admin deletion, without password).
// Requires choosing object fate ("delete" or "keep") and typing the login name.

import { useId, useState, type FormEvent, type KeyboardEvent } from "react";
import { errorText, noSuchRoute, type ObjectsFate } from "../../moot";
import styles from "./DeleteAccount.module.css";

interface Props {
  /** True for self-deletion; false when an admin is deleting another player. */
  own: boolean;
  /** Display name and login handle required for confirmation. */
  name: string;
  login: string;
  /** Whether to require the current password before submitting. */
  askPassword: boolean;
  /** Perform account deletion; throws on server error. */
  onDelete: (objects: ObjectsFate, password?: string) => Promise<void>;
  onClose: () => void;
}

export const NO_DELETING = "This server can't delete accounts.";

/** Explain the consequences of the selected object-fate option. */
export function fateText(objects: ObjectsFate, own: boolean, name: string): string {
  const [whose, they] = own ? ["Your", "you"] : ["Their", "they"];
  const carried = ` What ${they} carry that others own goes home.`;
  return objects === "delete"
    ? `${whose} player and everything ${they} made are recycled.${carried}`
    : `${whose} player becomes a thing called “${name} (former player)”. It keeps everything ${they} made, where it is.${carried}`;
}

/** Validate required confirmation fields before sending the delete request. */
export function deleteProblem(
  { own, login, askPassword }: Pick<Props, "own" | "login" | "askPassword">,
  objects: ObjectsFate | null,
  typed: string,
  password: string,
): string | null {
  if (objects === null) return own ? "Choose what happens to what you made." : "Choose what happens to what they made.";
  if (typed.trim().toLowerCase() !== login.toLowerCase()) return `Type ${login} to confirm.`;
  if (askPassword && !password) return "Enter your password to confirm.";
  return null;
}

export function DeleteAccount({ own, name, login, askPassword, onDelete, onClose }: Props) {
  const id = useId();
  const [objects, setObjects] = useState<ObjectsFate | null>(null);
  const [typed, setTyped] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const problem = deleteProblem({ own, login, askPassword }, objects, typed, password);
    if (problem || objects === null) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onDelete(objects, askPassword ? password : undefined);
    } catch (err) {
      setError(noSuchRoute(err) ? NO_DELETING : errorText(err));
      setBusy(false);
    }
  }

  function onKeyDown(e: KeyboardEvent) {
    if (e.key !== "Escape") return;
    e.stopPropagation(); // keep Escape from closing the underlying menu or pane
    if (!busy) onClose();
  }

  return (
    <div className={styles.backdrop} onPointerDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div
        className={styles.dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        aria-describedby={`${id}-what`}
        onKeyDown={onKeyDown}
      >
        <h2 id={`${id}-title`} className={styles.title}>
          Delete {own ? "your account" : `${name}'s account`}
        </h2>
        <p id={`${id}-what`}>
          {own
            ? "You are logged out and your login is deleted for good. You can't log in as this player again."
            : `${name} is logged out everywhere and their login is deleted for good. They can't log in as this player again.`}
        </p>
        <form className={styles.form} onSubmit={submit} noValidate>
          <fieldset className={styles.choices}>
            <legend>What {own ? "you" : "they"} made</legend>
            <label className={styles.choice}>
              <input
                type="radio"
                name={`${id}-objects`}
                checked={objects === "delete"}
                autoFocus
                onChange={() => setObjects("delete")}
              />
              {own ? "Delete everything I made" : "Delete everything they made"}
            </label>
            <label className={styles.choice}>
              <input
                type="radio"
                name={`${id}-objects`}
                checked={objects === "keep"}
                onChange={() => setObjects("keep")}
              />
              {own ? "Leave my things to the world" : "Leave their things to the world"}
            </label>
            {objects && <p className={styles.hint}>{fateText(objects, own, name)}</p>}
          </fieldset>
          <label htmlFor={`${id}-login`}>
            Type <code>{login}</code> to confirm
          </label>
          <input
            id={`${id}-login`}
            className="field"
            autoComplete="off"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
          />
          {askPassword && (
            <>
              <label htmlFor={`${id}-password`}>Your password</label>
              <input
                id={`${id}-password`}
                className="field"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </>
          )}
          {error && (
            <p className="problem" role="alert">
              {error}
            </p>
          )}
          <span className={styles.buttons}>
            <button type="submit" className={`button danger strong${busy ? " busy" : ""}`} disabled={busy}>
              Delete
            </button>
            <button type="button" className="button" disabled={busy} onClick={onClose}>
              Cancel
            </button>
          </span>
        </form>
      </div>
    </div>
  );
}
