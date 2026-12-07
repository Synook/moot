// Lazy-loaded passkeys section inside AccountMenu: lists registered passkeys
// with add and delete flows. Server returns 409 when deleting the account's
// last remaining sign-in method.

import { useEffect, useId, useState, type FormEvent } from "react";
import { api, errorText, whenLabel, type Passkey } from "../../moot";
import { aborted, addPasskey, deviceName, passkeyErrorText } from "../../passkeys";
import { passkeysSupported } from "../../passkeySupport";
import styles from "./AccountMenu.module.css";

/** Format creation and last-used timestamps for a passkey list item. */
export function passkeyDates(passkey: Pick<Passkey, "created_at" | "last_used">): string {
  const used = passkey.last_used === null ? "never used" : `last used ${whenLabel(passkey.last_used)}`;
  return `added ${whenLabel(passkey.created_at)}, ${used}`;
}

/** Helper copy shown beneath the passkey name field. */
export const NAME_HINT = "The device it is on, such as Phone.";

const MAX_PASSKEY_NAME = 60;

/** Account passkeys section for listing, registering, and deleting passkeys. */
export function PasskeysSection({
  onSaid,
  onChanged,
  onBusy,
}: {
  /** Report a completed action in the parent menu's status banner. */
  onSaid: (text: string) => void;
  /** Notify the parent menu to refetch `/api/me` after passkey changes. */
  onChanged: () => void;
  /** Clear any stale status notice before starting an async action. */
  onBusy: () => void;
}) {
  const id = useId();
  const [list, setList] = useState<Passkey[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const supported = passkeysSupported();

  useEffect(() => {
    let cancelled = false;
    api.passkeys().then(
      (found) => !cancelled && setList(Array.isArray(found) ? found : []),
      (err) => !cancelled && setProblem(`Could not list your passkeys. ${errorText(err)}`),
    );
    return () => {
      cancelled = true;
    };
  }, []);

  async function add(e: FormEvent) {
    e.preventDefault();
    const called = name.trim().replace(/\s+/g, " "); // blank falls back to server default name
    setBusy(true);
    setProblem(null);
    onBusy();
    try {
      const made = await addPasskey(called || undefined);
      setList((now) => [...(now ?? []).filter((p) => p.id !== made.id), made]);
      setAdding(false);
      onSaid(`Added the passkey ${made.name || called || "Passkey"}`);
      onChanged();
    } catch (err) {
      if (!aborted(err)) setProblem(passkeyErrorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function remove(passkey: Passkey) {
    if (!window.confirm(`Delete the passkey ${passkey.name}? You can't log in with it after that.`)) return;
    setBusy(true);
    setProblem(null);
    onBusy();
    try {
      await api.deletePasskey(passkey.id);
      setList((now) => (now ?? []).filter((p) => p.id !== passkey.id));
      onSaid(`Deleted the passkey ${passkey.name}`);
      onChanged();
    } catch (err) {
      setProblem(errorText(err)); // for example, 409 when deleting the last sign-in method
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={styles.passkeys} aria-labelledby={`${id}-head`}>
      <h3 id={`${id}-head`} className={styles.subhead}>
        Passkeys
      </h3>
      {list === null && !problem && <p className={styles.hint}>Asking…</p>}
      {list !== null && list.length === 0 && (
        <p className={styles.hint}>None yet. A passkey logs you in without a password.</p>
      )}
      {list !== null && list.length > 0 && (
        <ul className={styles.passkeyList} aria-label="Your passkeys">
          {list.map((p) => (
            <li key={p.id} className={styles.passkeyRow}>
              <span className={styles.passkeyName}>{p.name}</span>
              <span className={styles.hint}>{passkeyDates(p)}</span>
              <button
                type="button"
                className="link"
                disabled={busy}
                aria-label={`Delete the passkey ${p.name}`}
                onClick={() => void remove(p)}
              >
                Delete
              </button>
            </li>
          ))}
        </ul>
      )}
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
      {!supported ? (
        <p className={styles.hint}>This browser can't make passkeys.</p>
      ) : adding ? (
        <form className={styles.password} aria-label="Add a passkey" onSubmit={add}>
          <label htmlFor={`${id}-name`}>Passkey name</label>
          <input
            id={`${id}-name`}
            className="field"
            maxLength={MAX_PASSKEY_NAME}
            placeholder="Passkey"
            aria-describedby={`${id}-name-hint`}
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <p id={`${id}-name-hint`} className={styles.hint}>
            {NAME_HINT}
          </p>
          <span className={styles.buttons}>
            <button type="submit" className={`button primary${busy ? " busy" : ""}`} disabled={busy}>
              Add
            </button>
            <button type="button" className="button" disabled={busy} onClick={() => setAdding(false)}>
              Cancel
            </button>
          </span>
        </form>
      ) : (
        <span className={styles.actions}>
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => {
              setName(deviceName());
              setProblem(null);
              setAdding(true);
            }}
          >
            Add a passkey
          </button>
        </span>
      )}
    </section>
  );
}
