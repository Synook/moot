// Lazy-loaded AccountMenu form to remove a password when another sign-in
// method (passkey or OIDC provider) is configured. Requires the current
// password and surfaces server rejections (403 wrong password, 409 last method).

import { useId, useState, type FormEvent } from "react";
import { api, errorText, type Me } from "../../moot";
import styles from "./AccountMenu.module.css";

/**
 * Format remaining non-password sign-in methods (for example, "with your
 * passkey" or "with your passkeys or GitHub"), or null if none exist.
 */
export function otherWaysIn(me: Pick<Me, "identity" | "passkeys">): string | null {
  const keys = me.passkeys ?? 0;
  const ways = [
    ...(keys > 0 ? [keys === 1 ? "your passkey" : "your passkeys"] : []),
    ...(me.identity ? [me.identity.provider] : []),
  ];
  return ways.length > 0 ? `with ${ways.join(" or ")}` : null;
}

/** Confirmation form to remove the account password using the current password. */
export function RemovePasswordForm({
  me,
  onCancel,
  onRemoved,
}: {
  /** Account details providing the login name and remaining sign-in methods. */
  me: Pick<Me, "login" | "identity" | "passkeys">;
  onCancel: () => void;
  /** Called with confirmation text once the password has been removed. */
  onRemoved: (text: string) => void;
}) {
  const id = useId();
  const [current, setCurrent] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const ways = otherWaysIn(me) ?? "with a passkey or the provider";

  async function remove(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api.removePassword(current);
      onRemoved(`Password removed. You log in ${ways} now. You are logged out everywhere else.`);
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  }

  return (
    <form className={styles.password} aria-label="Remove password" aria-describedby={`${id}-means`} onSubmit={remove}>
      {/* Hidden username field so password managers associate this credential. */}
      <input type="text" name="username" autoComplete="username" value={me.login} readOnly hidden />
      <p id={`${id}-means`} className={styles.means}>
        After this, you log in {ways}.
      </p>
      <label htmlFor={`${id}-current`}>Current password</label>
      <input
        id={`${id}-current`}
        className="field"
        type="password"
        autoComplete="current-password"
        required
        autoFocus
        value={current}
        onChange={(e) => setCurrent(e.target.value)}
      />
      {error && (
        <p className="problem" role="alert">
          {error}
        </p>
      )}
      <span className={styles.buttons}>
        <button type="submit" className={`button primary${busy ? " busy" : ""}`} disabled={busy}>
          Remove
        </button>
        <button type="button" className="button" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </span>
    </form>
  );
}
