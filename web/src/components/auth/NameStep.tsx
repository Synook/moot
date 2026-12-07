// OIDC sign-up name-selection screen (`/?signup=oidc`). Fetches the pending
// sign-up (`GET /api/signup/oidc`), collects login name and optional age/terms
// consent, and completes registration via `POST /api/signup/oidc`. Returns to
// Login if the pending sign-up expires or is missing.

import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  api,
  ApiError,
  asksConsent,
  errorText,
  passwordRule,
  type Consent,
  type Me,
  type PasswordRules,
  type PendingSignup,
} from "../../moot";
import { ConsentCheck, consentRefusal } from "./Consent";
import styles from "./Login.module.css";

interface Props {
  onLoggedIn: (me: Me) => void;
  /** Return to the login screen with an optional status message (for example, expired sign-up). */
  onBack: (message: string) => void;
}

/** Lowercase the first character so a standalone rule sentence fits inline. */
const lowerFirst = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);

/** Helper copy noting that the login also sets the initial character name. */
export const FIRST_NAME = "Your login is your first name in the world too. Type @name there to change it.";

export const NOTHING_WAITS =
  "No sign-up is waiting for a name. A sign-up waits 10 minutes at most. Log in again to start another.";

/** Return true if the server reports 404 (no pending OIDC sign-up in this session). */
async function nothingWaits(): Promise<boolean> {
  try {
    await api.pendingSignup();
    return false;
  } catch (err) {
    return err instanceof ApiError && err.status === 404;
  }
}

export function NameStep({ onLoggedIn, onBack }: Props) {
  const [pending, setPending] = useState<PendingSignup | null>(null);
  const [invitation, setInvitation] = useState<{ world: string | null; note: string | null } | null>(null);
  const [consent, setConsent] = useState<Consent | null | undefined>(undefined); // undefined while loading
  const [rules, setRules] = useState<PasswordRules | undefined>(undefined);
  const [accepted, setAccepted] = useState(false);
  const [login, setLogin] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  const consentBox = useRef<HTMLInputElement>(null);
  const back = useRef(onBack);
  useEffect(() => {
    back.current = onBack;
  });

  // Load consent requirements and password rules; default to none on failure.
  useEffect(() => {
    let cancelled = false;
    api.auth().then(
      (found) => {
        if (cancelled) return;
        setRules(found?.password_rules);
        setConsent(asksConsent(found?.consent) ? found.consent : null);
      },
      () => !cancelled && setConsent(null),
    );
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    api.pendingSignup().then(
      (found) => {
        if (cancelled) return;
        setPending(found);
        setLogin(found.login ?? "");
        if (!found.invite) return;
        // Fetch invite metadata to display world name and note if valid.
        api.invite(found.invite).then(
          (probe) => {
            if (cancelled || !probe || probe.valid !== true) return;
            setInvitation({ world: probe.world || null, note: probe.note || null });
          },
          () => {}, // ignore probe errors; Join will surface any invite rejection
        );
      },
      (err) => {
        if (cancelled) return;
        back.current(err instanceof ApiError && err.status === 404 ? NOTHING_WAITS : errorText(err));
      },
    );
    return () => {
      cancelled = true;
    };
  }, []);

  async function join(e: FormEvent) {
    e.preventDefault();
    if (consent && !accepted) {
      setError(consentRefusal(consent));
      consentBox.current?.focus();
      return;
    }
    setBusy(true);
    setError("");
    try {
      onLoggedIn(await api.completeSignup(login.trim(), undefined, !!consent && accepted));
    } catch (err) {
      // If a 403 indicates the pending sign-up expired or completed elsewhere, return to Login.
      if (err instanceof ApiError && err.status === 403 && (await nothingWaits())) {
        onBack(errorText(err));
        return;
      }
      setError(errorText(err));
      setBusy(false);
      field.current?.select();
    }
  }

  if (pending === null || consent === undefined) return <main className={styles.welcome} aria-busy="true" />;

  const who = pending.username ? ` as ${pending.username}` : "";
  return (
    <main className={styles.welcome}>
      <h1>Choose your name</h1>
      <p className={styles.lede}>
        You logged in with {pending.provider}
        {who}. Choose your name here.
      </p>
      {invitation && (
        <section className={styles.invitation} aria-label="Invite">
          <p className={styles.invited}>
            {invitation.world ? `You're invited to ${invitation.world}.` : "You're invited."}
          </p>
          {invitation.note && <p className={styles.note}>{invitation.note}</p>}
        </section>
      )}
      <form className={styles.account} onSubmit={join} aria-label="Choose your name">
        <label htmlFor="name-login">Login</label>
        <input
          id="name-login"
          ref={field}
          className="field"
          autoComplete="username"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          maxLength={24}
          required
          autoFocus
          value={login}
          onChange={(e) => setLogin(e.target.value)}
        />
        {consent && <ConsentCheck consent={consent} checked={accepted} onChange={setAccepted} inputRef={consentBox} />}
        <p className={styles.error} role="alert">
          {error}
        </p>
        <div className={styles.buttons}>
          <button type="submit" className={`button primary${busy ? " busy" : ""}`} disabled={busy}>
            Join
          </button>
          <button type="button" className="button" disabled={busy} onClick={() => onBack("")}>
            Back
          </button>
        </div>
        <p className={styles.hint}>{FIRST_NAME}</p>
        <p className={styles.hint}>
          It is 2 to 24 letters, digits or underscores, and starts with a letter. You log in with {pending.provider}, so
          you need no password here.
        </p>
        <p className={styles.hint}>
          To set a password later, use the menu on your name. It needs {lowerFirst(passwordRule(rules))}
        </p>
      </form>
    </main>
  );
}
