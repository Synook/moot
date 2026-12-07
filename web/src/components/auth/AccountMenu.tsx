// Header account popover: sign-in status, OIDC link/unlink, password management,
// passkeys, pronouns, account export, logout, and self-deletion.

import {
  lazy,
  Suspense,
  useEffect,
  useId,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import {
  ACCOUNT_EXPORT,
  api,
  errorText,
  oidcLoginPath,
  passwordRule,
  versionLabel,
  type AuthInfo,
  type Me,
  type ObjectsFate,
} from "../../moot";
import { linkedText, signInErrorText, SOME_PROVIDER, type Arrival } from "../../signin";
import { DeleteAccount } from "./DeleteAccount";
import { PronounsEntry } from "./Pronouns";
import styles from "./AccountMenu.module.css";

/** Lazy-loaded passkeys section so worlds without passkeys avoid downloading it. */
const PasskeysSection = lazy(() => import("./Passkeys").then((m) => ({ default: m.PasskeysSection })));
/** Lazy-loaded password removal form. */
const RemovePasswordForm = lazy(() => import("./RemovePassword").then((m) => ({ default: m.RemovePasswordForm })));

interface Props {
  me: Me;
  /** OIDC redirect outcome while logged in; opens the menu immediately to display it. */
  arrival?: Arrival | null;
  onLogOut: () => void;
  /** Called after account mutations so the caller refetches /api/me. */
  onChanged: () => void;
  /** Self-delete handler; resolves once deleted and returned to the login screen. */
  onDeleteAccount?: (objects: ObjectsFate, password?: string) => Promise<void>;
  /** Summary of grants and quota shown inside the menu for narrow viewports where the header hides it. */
  about?: string;
  className?: string;
}

type Notice = { text: string; tone: "ok" | "error" };

const passkeyCount = (n: number) => (n === 1 ? "a passkey" : `${n} passkeys`);

/** Describe the account's active sign-in methods (OIDC provider, password, passkeys). */
export function signInLabel(me: Pick<Me, "identity" | "has_password" | "passkeys">): string {
  const identity = me.identity;
  const keys = me.passkeys ?? 0;
  if (identity) {
    const who = `You log in with ${identity.provider}${identity.username ? ` as ${identity.username}` : ""}`;
    return keys > 0 ? `${who} or ${passkeyCount(keys)}.` : `${who}.`;
  }
  if (me.has_password === false) {
    return keys > 0 ? `You log in with ${passkeyCount(keys)} only.` : "You have no password, passkey or provider.";
  }
  return keys > 0 ? `You log in with a password or ${passkeyCount(keys)}.` : "You log in with a password only.";
}

export function AccountMenu(props: Props) {
  const { me, arrival = null, onLogOut, onChanged, onDeleteAccount, about, className = "" } = props;
  const id = useId();
  const [open, setOpen] = useState(arrival !== null);
  const [auth, setAuth] = useState<AuthInfo | null>(null);
  const [arrived, setArrived] = useState(arrival); // shown until superseded by a local notice
  const [notice, setNotice] = useState<Notice | null>(null);
  const [changing, setChanging] = useState(false); // password form open
  const [removing, setRemoving] = useState(false); // remove-password form open
  const [deleting, setDeleting] = useState(false); // delete-account dialog open
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const deleteButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    let cancelled = false;
    api.auth().then(
      (found) => !cancelled && setAuth(found && typeof found === "object" ? found : null),
      () => {}, // older servers lack /api/auth; skip OIDC linking
    );
    return () => {
      cancelled = true;
    };
  }, []);

  // Close popover on outside pointer down.
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [open]);

  function onKeyDown(e: KeyboardEvent) {
    if (e.key !== "Escape" || !open) return;
    e.stopPropagation(); // prevent Escape from bubbling to the console
    setOpen(false);
    button.current?.focus();
  }

  const identity = me.identity ?? null;
  const known = typeof me.has_password === "boolean"; // server reports sign-in method fields
  const leaves = me.consent !== undefined; // server supports account export and deletion
  const provider = auth?.oidc?.name || null;
  const providerName = identity?.provider ?? provider ?? SOME_PROVIDER;
  const version = versionLabel(auth?.version);
  // Allow removing the password only when a passkey or OIDC provider remains (server returns 409 otherwise).
  const removable = me.has_password === true && ((me.passkeys ?? 0) > 0 || identity !== null);

  /** Replace any OIDC arrival notice with a local status message. */
  function say(next: Notice | null) {
    setArrived(null);
    setNotice(next);
  }

  const shown: Notice | null =
    notice ??
    (arrived?.kind === "linked"
      ? { text: linkedText(providerName), tone: "ok" }
      : arrived?.kind === "error"
        ? { text: signInErrorText(arrived.error, providerName), tone: "error" }
        : null);

  async function unlink() {
    setBusy(true);
    say(null);
    try {
      await api.unlinkIdentity();
      say({ text: `Unlinked from ${providerName}. You log in with your password now.`, tone: "ok" });
      onChanged();
    } catch (err) {
      say({ text: errorText(err), tone: "error" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={`${styles.menu} ${className}`} ref={box} onKeyDown={onKeyDown}>
      <button
        ref={button}
        type="button"
        className={styles.toggle}
        aria-expanded={open}
        aria-controls={id}
        title="Your account, and Log out"
        onClick={() => setOpen((o) => !o)}
      >
        {me.name} (#{me.player})
      </button>
      {open && (
        <div id={id} className={styles.popover} role="group" aria-label="Account">
          {known && <p className={styles.how}>{signInLabel(me)}</p>}
          {about && <p className={styles.about}>{about}</p>}
          {shown && (
            <p className={styles.notice} data-tone={shown.tone} role={shown.tone === "error" ? "alert" : "status"}>
              {shown.text}
            </p>
          )}
          <PronounsEntry player={me.player} onSaid={(text, tone) => say({ text, tone })} />
          {known && (
            <div className={styles.actions}>
              {provider && !identity && (
                // Full-page navigation to the OIDC provider rather than a fetch request.
                <a className="button" href={oidcLoginPath({ link: true })}>
                  Link {provider}
                </a>
              )}
              {identity && (
                <button type="button" className="button" disabled={busy} onClick={() => void unlink()}>
                  Unlink {identity.provider}
                </button>
              )}
              <button
                type="button"
                className="button"
                aria-expanded={changing}
                disabled={busy}
                onClick={() => {
                  say(null);
                  setRemoving(false);
                  setChanging((c) => !c);
                }}
              >
                {me.has_password ? "Change password" : "Set a password"}
              </button>
              {removable && (
                <button
                  type="button"
                  className="link"
                  aria-expanded={removing}
                  disabled={busy}
                  onClick={() => {
                    say(null);
                    setChanging(false);
                    setRemoving((r) => !r);
                  }}
                >
                  Remove password
                </button>
              )}
            </div>
          )}
          {known && changing && (
            <PasswordForm
              login={me.login}
              hasPassword={me.has_password === true}
              rule={passwordRule(auth?.password_rules)}
              onCancel={() => setChanging(false)}
              onSaved={(text) => {
                setChanging(false);
                say({ text, tone: "ok" });
                onChanged();
              }}
            />
          )}
          {known && removing && removable && (
            <Suspense fallback={<p className={styles.hint}>Remove password…</p>}>
              <RemovePasswordForm
                me={me}
                onCancel={() => setRemoving(false)}
                onRemoved={(text) => {
                  setRemoving(false);
                  say({ text, tone: "ok" });
                  onChanged(); // refresh /api/me so the button switches back to Set a password
                }}
              />
            </Suspense>
          )}
          {auth?.passkeys === true && (
            <Suspense fallback={<p className={styles.hint}>Passkeys…</p>}>
              <PasskeysSection
                onSaid={(text) => say({ text, tone: "ok" })}
                onChanged={onChanged}
                onBusy={() => say(null)}
              />
            </Suspense>
          )}
          {leaves && (
            <div className={styles.actions}>
              {/* Direct file download link handled by the browser. */}
              <a className="button" href={ACCOUNT_EXPORT} download>
                Export my data
              </a>
            </div>
          )}
          <div className={styles.foot}>
            {version && <p className={styles.version}>{version}</p>}
            <button type="button" className="button" onClick={onLogOut}>
              Log out
            </button>
          </div>
          {leaves && onDeleteAccount && known && (
            // Visually separated below a divider and opposite Log out to prevent accidental clicks.
            <>
              <hr className={styles.apart} />
              <div className={styles.danger}>
                <button
                  ref={deleteButton}
                  type="button"
                  className="button danger"
                  aria-haspopup="dialog"
                  onClick={() => {
                    say(null);
                    setChanging(false);
                    setRemoving(false);
                    setDeleting(true);
                  }}
                >
                  Delete account
                </button>
              </div>
            </>
          )}
        </div>
      )}
      {open && deleting && onDeleteAccount && (
        <DeleteAccount
          own
          name={me.name}
          login={me.login}
          askPassword={me.has_password === true}
          onDelete={onDeleteAccount}
          onClose={() => {
            setDeleting(false);
            deleteButton.current?.focus();
          }}
        />
      )}
    </div>
  );
}

/** Validation message shown when the two new-password fields do not match. */
export const PASSWORDS_DIFFER = "The passwords differ";

/** Guidance appended to the server password requirement string. */
export const NOT_GUESSED = "Pick one that is hard to guess.";

/** Form for setting an initial password or changing an existing password. */
function PasswordForm({
  login,
  hasPassword,
  rule,
  onCancel,
  onSaved,
}: {
  login: string;
  hasPassword: boolean;
  /** Human-readable password requirement (for example, "At least 10 characters."). */
  rule: string;
  onCancel: () => void;
  onSaved: (text: string) => void;
}) {
  const id = useId();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function save(e: FormEvent) {
    e.preventDefault();
    if (next !== again) {
      setError(PASSWORDS_DIFFER);
      return;
    }
    setBusy(true);
    setError("");
    try {
      await api.setPassword(next, hasPassword ? current : undefined);
      onSaved(
        hasPassword
          ? "Password changed. You are logged out everywhere else."
          : "Password set. You can log in with it too. You are logged out everywhere else.",
      );
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  }

  return (
    <form className={styles.password} aria-label={hasPassword ? "Change password" : "Set a password"} onSubmit={save}>
      {/* Hidden username field so password managers associate this credential. */}
      <input type="text" name="username" autoComplete="username" value={login} readOnly hidden />
      {hasPassword && (
        <>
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
        </>
      )}
      <label htmlFor={`${id}-new`}>New password</label>
      <input
        id={`${id}-new`}
        className="field"
        type="password"
        autoComplete="new-password"
        aria-describedby={`${id}-rule`}
        required
        autoFocus={!hasPassword}
        value={next}
        onChange={(e) => setNext(e.target.value)}
      />
      <p id={`${id}-rule`} className={styles.hint}>
        {rule} {NOT_GUESSED}
      </p>
      <label htmlFor={`${id}-again`}>New password again</label>
      <input
        id={`${id}-again`}
        className="field"
        type="password"
        autoComplete="new-password"
        required
        value={again}
        onChange={(e) => setAgain(e.target.value)}
      />
      {error && (
        <p className="problem" role="alert">
          {error}
        </p>
      )}
      <span className={styles.buttons}>
        <button type="submit" className={`button primary${busy ? " busy" : ""}`} disabled={busy}>
          Save password
        </button>
        <button type="button" className="button" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </span>
    </form>
  );
}
