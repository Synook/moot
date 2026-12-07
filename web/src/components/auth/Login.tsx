// Login and sign-up page supporting password login, OIDC providers, passkeys,
// invitation links (`?invite=`), password rules, and terms/age consent.

import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import {
  api,
  ApiError,
  asksConsent,
  errorText,
  GUIDE_PATH,
  noSuchRoute,
  oidcLoginPath,
  passwordRule,
  versionLabel,
  type AuthInfo,
  type Me,
} from "../../moot";
import { conditionalAvailable, passkeysSupported } from "../../passkeySupport";
import { inviteRefusal, linkedText, signInErrorText, SOME_PROVIDER, type Arrival } from "../../signin";
import { PASSWORDS_DIFFER } from "./AccountMenu";
import { ConsentCheck, consentRefusal, TermsLink } from "./Consent";
import styles from "./Login.module.css";

interface Props {
  message?: string;
  /** Invite code from the URL query string, if present. */
  invite?: string | null;
  /** OIDC redirect outcome, if the page arrived from the provider. */
  arrival?: Arrival | null;
  onLoggedIn: (me: Me) => void;
}

/** Validation status of the current invite code. */
type Invitation =
  | { state: "none" }
  | { state: "checking" }
  | { state: "good"; world: string | null; note: string | null }
  | { state: "bad" };

/** Active form mode: password login or expanded sign-up form. */
type View = "login" | "signup";

export const INVITE_NO_GOOD = "This invite no longer works. It is used up, expired or revoked.";
/** Fallback world name used until `/api/auth` provides one. */
export const DEFAULT_WORLD = "Moot";
/** Client-side validation copy for missing sign-up credentials. */
export const TYPE_LOGIN_AND_PASSWORD = "Enter a login and a password.";
export const TYPE_LOGIN = "Enter a login.";
/** Copy shown in "New here?" when public sign-up is closed. */
export const SIGNUP_CLOSED_HERE = "Sign-up is closed. Ask a wizard for an invite.";
/** Helper copy describing login naming rules on the sign-up form. */
export const LOGIN_RULE =
  "Use letters, digits or underscores. It is your first name in the world too. Type @name there to change it.";
/** Hint shown under the passkey sign-in button. */
export const PASSKEYS_LATER = "Add a passkey from the account menu once you have an account.";

export function Login({ message = "", invite = null, arrival = null, onLoggedIn }: Props) {
  const id = useId();
  const [auth, setAuth] = useState<AuthInfo | null | undefined>(undefined); // undefined while loading; null if unsupported
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState(message); // login form error
  const [signupError, setSignupError] = useState(""); // sign-up form error
  const [busy, setBusy] = useState(false);
  const [invitation, setInvitation] = useState<Invitation>(invite ? { state: "checking" } : { state: "none" });
  const [closed, setClosed] = useState(false); // set after a 403 closed-signup response
  const [view, setView] = useState<View | null>(null); // null defers to invite state until user toggles
  const [passwordOpened, setPasswordOpened] = useState(false); // reveals password login in OIDC-only worlds
  const [accepted, setAccepted] = useState(false); // consent checkbox state
  const [asked, setAsked] = useState(0); // incremented to refetch /api/auth
  const [offered, setOffered] = useState(0); // incremented to restart passkey conditional mediation
  const [passkeyProblem, setPasskeyProblem] = useState(""); // passkey error when password form is hidden
  const passwordField = useRef<HTMLInputElement>(null);
  const loginField = useRef<HTMLInputElement>(null);
  const againField = useRef<HTMLInputElement>(null);
  const consentBox = useRef<HTMLInputElement>(null);
  const suggesting = useRef<AbortController | null>(null); // active conditional-mediation passkey request
  const signedIn = useRef(onLoggedIn);
  useEffect(() => {
    signedIn.current = onLoggedIn;
  });

  useEffect(() => {
    let cancelled = false;
    api.auth().then(
      (found) => !cancelled && setAuth(found && typeof found === "object" ? found : null),
      // Older server without /api/auth or transient failure; keep any previously loaded auth config.
      () => !cancelled && setAuth((was) => (was === undefined ? null : was)),
    );
    return () => {
      cancelled = true;
    };
  }, [asked]);

  useEffect(() => {
    if (!invite) return;
    let cancelled = false;
    api.invite(invite).then(
      (probe) => {
        if (cancelled) return;
        if (probe && probe.valid === true) {
          const world = typeof probe.world === "string" && probe.world ? probe.world : null;
          setInvitation({ state: "good", world, note: probe.note || null });
        } else setInvitation({ state: "bad" });
      },
      (err) => {
        if (cancelled) return;
        // 404/405 means invites are unsupported; on transient errors keep the code so signup can still try it.
        setInvitation(noSuchRoute(err) ? { state: "none" } : { state: "good", world: null, note: null });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [invite]);

  const checking = invitation.state === "checking";
  const invited = invitation.state === "good";
  const code = invited ? (invite ?? undefined) : undefined;
  const provider = auth?.oidc?.name || null;
  const providerName = provider ?? SOME_PROVIDER;
  const passwords = auth?.password !== false; // false in OIDC-only worlds
  // Sign-up is open unless explicitly disabled without a valid or pending invite.
  const mayJoin = !closed && (auth?.signup !== false || invited || checking);
  const passwordSignup = passwords && mayJoin;
  const providerSignup = provider !== null && mayJoin;
  const consent = asksConsent(auth?.consent) ? auth.consent : null;
  const version = versionLabel(auth?.version);
  const rule = passwordRule(auth?.password_rules);
  const passkeys = auth?.passkeys === true && passkeysSupported();
  const passkeySignup = passkeys && auth?.password === true && passwordSignup && (auth?.signup === true || invited);
  // Default to the sign-up form when arriving with a valid or pending invite.
  const signingUp = passwordSignup && (view ?? (invite && (checking || invited) ? "signup" : "login")) === "signup";
  const passwordShown = !signingUp && (!provider || passwords || passwordOpened);

  // Start WebAuthn conditional mediation (autofill passkey suggestions) when supported.
  useEffect(() => {
    if (!passkeys || !passwordShown) return;
    const controller = new AbortController();
    suggesting.current = controller;
    void (async () => {
      if (!(await conditionalAvailable()) || controller.signal.aborted) return;
      const webauthn = await import("../../passkeys");
      try {
        const me = await webauthn.signInWithPasskey({ conditional: true, signal: controller.signal });
        if (!controller.signal.aborted) signedIn.current(me);
      } catch (err) {
        if (controller.signal.aborted || err instanceof DOMException) return; // dismissed or aborted
        // Stop retrying if options fetch failed (for example, rate-limited or offline) to avoid a loop.
        if (err instanceof webauthn.NoOptions) return;
        setError(webauthn.passkeyErrorText(err)); // surface verification error and re-arm suggestions
        setOffered((n) => n + 1);
      }
    })();
    return () => {
      controller.abort();
      if (suggesting.current === controller) suggesting.current = null;
    };
  }, [passkeys, passwordShown, offered]);

  /**
   * Prompt for a passkey via the browser modal, scoping to the typed login if
   * present. Aborts any pending conditional-mediation request first.
   */
  async function passkeySignIn() {
    suggesting.current?.abort(); // WebAuthn allows only one pending credentials.get request
    const say = passwordShown ? setError : setPasskeyProblem;
    setBusy(true);
    say("");
    const webauthn = await import("../../passkeys");
    try {
      onLoggedIn(await webauthn.signInWithPasskey({ login: passwordShown ? login.trim() || undefined : undefined }));
    } catch (err) {
      if (!webauthn.aborted(err)) say(webauthn.passkeyErrorText(err));
      setBusy(false);
      setOffered((n) => n + 1);
    }
  }

  async function logIn(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      onLoggedIn(await api.login(login.trim(), password));
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
      passwordField.current?.select();
    }
  }

  /** Show a client-side sign-up error and focus the invalid field. */
  function refuse(why: string, field: HTMLInputElement | null) {
    setSignupError(why);
    field?.focus();
  }

  /** Update page state when the server rejects a sign-up (403 closed/invalid invite, 400 refreshed rules). */
  function refused(err: unknown) {
    if (err instanceof ApiError && err.status === 403) {
      // With an active invite code, 403 means the invite failed; otherwise public sign-up is closed.
      if (code) setInvitation({ state: "bad" });
      else setClosed(true);
    }
    // Re-fetch /api/auth on 400 in case consent or password rules changed since page load.
    if (err instanceof ApiError && err.status === 400) setAsked((n) => n + 1);
  }

  async function signUp(e: FormEvent) {
    e.preventDefault();
    setView("signup"); // lock view in sign-up mode even if invite state changes
    const empty = !login.trim() ? loginField.current : !password ? passwordField.current : null;
    if (empty) return refuse(TYPE_LOGIN_AND_PASSWORD, empty);
    if (password !== again) return refuse(PASSWORDS_DIFFER, againField.current);
    if (consent && !accepted) return refuse(consentRefusal(consent), consentBox.current);
    setBusy(true);
    setSignupError("");
    try {
      onLoggedIn(await api.signup(login.trim(), password, code, consent !== null && accepted));
    } catch (err) {
      refused(err);
      setSignupError(errorText(err));
      setBusy(false);
      passwordField.current?.select();
    }
  }

  /** Register a new passwordless account using a passkey named after this device. */
  async function passkeySignUp() {
    setView("signup");
    if (!login.trim()) return refuse(TYPE_LOGIN, loginField.current);
    if (consent && !accepted) return refuse(consentRefusal(consent), consentBox.current);
    setBusy(true);
    setSignupError("");
    const webauthn = await import("../../passkeys");
    try {
      const accept = consent !== null && accepted;
      const name = webauthn.deviceName();
      onLoggedIn(await webauthn.signUpWithPasskey({ login: login.trim(), invite: code, accept, name }));
    } catch (err) {
      refused(err);
      if (!webauthn.aborted(err)) setSignupError(webauthn.passkeyErrorText(err));
      setBusy(false);
    }
  }

  /** Switch between login and sign-up views, keeping entered values and clearing errors. */
  function show(next: View) {
    setView(next);
    setError("");
    setSignupError("");
  }

  /** Resolve the banner message for an OIDC redirect arrival, if any. */
  function arrivalText(): { text: string; tone: "ok" | "error" } | null {
    if (!arrival || arrival.kind === "signup") return null;
    if (arrival.kind === "linked") return { text: linkedText(providerName), tone: "ok" };
    if (arrival.error !== "invite") return { text: signInErrorText(arrival.error, providerName), tone: "error" };
    if (!invite) return { text: inviteRefusal("no-code"), tone: "error" };
    if (invitation.state === "checking") return null; // wait for invite probe to classify the error
    const probe = invitation.state === "bad" ? "bad" : invitation.state === "good" ? "good" : "unknown";
    return { text: inviteRefusal(probe), tone: "error" };
  }

  // Wait for `/api/auth` before rendering forms so auth methods do not jump.
  if (auth === undefined) return <main className={styles.welcome} aria-busy="true" />;

  const refusedInvite = arrival?.kind === "error" && arrival.error === "invite";
  // Display OIDC arrival notices, or fall back to an incoming page message when the password form is hidden.
  const said = arrivalText() ?? (message && !passwordShown ? { text: message, tone: "error" as const } : null);
  const providerPath = oidcLoginPath({ invite: invited || checking ? invite : null });
  /** Interleave auth options with "or" dividers. */
  const ways = (...each: ReactNode[]) =>
    each
      .filter(Boolean)
      .flatMap((way, i) => (i === 0 ? [way] : [<Or key={`or-${i}`} />, way]));

  const logInForm = passwordShown && (
    <form key="form" className={styles.account} onSubmit={logIn} aria-label="Log in">
      <label htmlFor={`${id}-login`}>Login</label>
      <input
        id={`${id}-login`}
        className="field"
        autoComplete={passkeys ? "username webauthn" : "username"}
        autoCapitalize="none"
        autoCorrect="off"
        spellCheck={false}
        maxLength={24}
        required
        autoFocus
        value={login}
        onChange={(e) => setLogin(e.target.value)}
      />
      <label htmlFor={`${id}-password`}>Password</label>
      <input
        id={`${id}-password`}
        ref={passwordField}
        className="field"
        type="password"
        autoComplete="current-password"
        required
        value={password}
        onChange={(e) => setPassword(e.target.value)}
      />
      <p className={styles.error} role="alert">
        {error}
      </p>
      <div className={styles.buttons}>
        <button type="submit" className="button primary" disabled={busy}>
          Log in
        </button>
      </div>
    </form>
  );
  const passkeyIn = passkeys && (
    <div key="passkey" className={styles.way}>
      <button
        type="button"
        className={`button ${styles.wayButton}`}
        disabled={busy}
        title="Uses the login you typed, if any"
        onClick={() => void passkeySignIn()}
      >
        Log in with a passkey
      </button>
      {!passwordShown && passkeyProblem && (
        <p className={styles.error} role="alert">
          {passkeyProblem}
        </p>
      )}
      <p className={styles.hint}>{PASSKEYS_LATER}</p>
    </div>
  );
  const providerIn = provider && (
    // Full-page navigation to the OIDC provider rather than a fetch request.
    <a
      key="provider"
      className={`button ${styles.wayButton}${passwordShown ? "" : " primary"}`}
      href={providerPath}
    >
      Log in with {provider}
    </a>
  );

  const signupForm = signingUp && (
    <form className={styles.account} onSubmit={signUp} aria-label="Sign up" noValidate>
      <label htmlFor={`${id}-new-login`}>Login</label>
      <input
        id={`${id}-new-login`}
        ref={loginField}
        className="field"
        autoComplete="username"
        autoCapitalize="none"
        autoCorrect="off"
        spellCheck={false}
        maxLength={24}
        aria-required="true"
        aria-describedby={`${id}-login-rule`}
        autoFocus
        value={login}
        onChange={(e) => setLogin(e.target.value)}
      />
      <p id={`${id}-login-rule`} className={styles.rule}>
        {LOGIN_RULE}
      </p>
      <label htmlFor="password-new">Password</label>
      <input
        id="password-new"
        ref={passwordField}
        className="field"
        type="password"
        autoComplete="new-password"
        aria-required="true"
        aria-describedby="password-rule"
        value={password}
        onChange={(e) => setPassword(e.target.value)}
      />
      {/* Display password requirements before the user types. */}
      <p id="password-rule" className={styles.rule}>
        {rule}
      </p>
      <label htmlFor={`${id}-again`}>Password again</label>
      <input
        id={`${id}-again`}
        ref={againField}
        className="field"
        type="password"
        autoComplete="new-password"
        aria-required="true"
        value={again}
        onChange={(e) => setAgain(e.target.value)}
      />
      {consent && <ConsentCheck consent={consent} checked={accepted} onChange={setAccepted} inputRef={consentBox} />}
      <p className={styles.error} role="alert">
        {signupError}
      </p>
      <div className={styles.buttons}>
        <button type="submit" className="button primary" disabled={busy || checking}>
          Sign up
        </button>
        <button type="button" className={`link ${styles.back}`} onClick={() => show("login")}>
          Back to log in
        </button>
      </div>
      {passkeySignup && (
        <>
          <Or />
          <div className={styles.way}>
            <button
              type="button"
              className={`button ${styles.wayButton}`}
              disabled={busy || checking}
              onClick={() => void passkeySignUp()}
            >
              Sign up with a passkey
            </button>
            <p className={styles.hint}>You need only a login, not a password.</p>
          </div>
        </>
      )}
    </form>
  );

  return (
    <main className={styles.welcome}>
      <h1>Log in to {auth?.world || DEFAULT_WORLD}</h1>
      <p className={styles.lede}>A text world you can program in Python.</p>
      {invited && (
        <section className={styles.invitation} aria-label="Invite">
          <p className={styles.invited}>
            {invitation.world ? `You're invited to ${invitation.world}.` : "You're invited."}
          </p>
          {invitation.note && <p className={styles.note}>{invitation.note}</p>}
        </section>
      )}
      {invitation.state === "bad" && !refusedInvite && <p className={styles.noGood}>{INVITE_NO_GOOD}</p>}
      {said && (
        <p className={styles.arrival} data-tone={said.tone} role={said.tone === "error" ? "alert" : "status"}>
          {said.text}
        </p>
      )}
      {!signingUp && (
        <section className={styles.part} aria-labelledby={`${id}-in`}>
          <h2 id={`${id}-in`}>Log in</h2>
          {/* Put the OIDC provider first and collapse password login behind a link in OIDC-only worlds. */}
          {passwordShown ? ways(logInForm, passkeyIn, providerIn) : ways(providerIn, passkeyIn)}
          {!passwordShown && (
            <button type="button" className="link" onClick={() => setPasswordOpened(true)}>
              Use a password
            </button>
          )}
        </section>
      )}
      <section className={styles.part} aria-labelledby={`${id}-new`}>
        <h2 id={`${id}-new`}>New here?</h2>
        {signingUp
          ? signupForm
          : passwordSignup && (
              <button type="button" className="button" disabled={busy || checking} onClick={() => show("signup")}>
                Sign up
              </button>
            )}
        {!signingUp && signupError && (
          <p className={styles.error} role="alert">
            {signupError}
          </p>
        )}
        {providerSignup && (
          <>
            {(signingUp || passwordSignup) && <Or />}
            <div className={styles.way}>
              {/* Uses the same OIDC entry point; new accounts land on NameStep after redirect. */}
              <a className={`button ${styles.wayButton}`} href={providerPath}>
                Sign up with {provider}
              </a>
              <p className={styles.hint}>You choose your name after.</p>
            </div>
          </>
        )}
        {!mayJoin && <p className={styles.hint}>{SIGNUP_CLOSED_HERE}</p>}
      </section>
      <footer className={styles.footer}>
        <a className="link" href={GUIDE_PATH} target="_blank" rel="noopener">
          Guides
        </a>
        {auth?.consent?.terms && <TermsLink>Terms</TermsLink>}
        {version && <span className={styles.version}>{version}</span>}
      </footer>
    </main>
  );
}

/** Horizontal "or" divider placed between alternative auth methods. */
function Or() {
  return (
    <p className={styles.or}>
      <span>or</span>
    </p>
  );
}
