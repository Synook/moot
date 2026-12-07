// Startup session check (`GET /api/me`). Renders nothing during the initial
// request to avoid flicker, transitions to the world on success or to Login on
// non-network errors, and retries automatically with backoff if the server is
// unreachable. Uses `aria-disabled` instead of `disabled` on "Try now" so
// automatic retries never steal keyboard focus.

import { api, ApiError, errorText, type Me } from "../../moot";
import styles from "./Login.module.css";
import { useRetry } from "../common/useRetry";

export { FIRST_CHECK_RETRY, LAST_CHECK_RETRY } from "../common/useRetry";

/** Heading shown when the server cannot be reached. */
export const UNREACHABLE = "Moot can't be reached yet.";
/** Status text shown while waiting for the next automatic retry. */
export const TRYING_AGAIN = "This page keeps trying by itself, so you can wait here.";
/** Status text shown while a retry attempt is in flight. */
export const TRYING_NOW = "Trying to reach Moot now.";

interface Props {
  /** Called with session info when `/api/me` succeeds. */
  onLoggedIn: (me: Me) => void;
  /** Called with an optional status message to transition to the login screen. */
  onLoggedOut: (message: string) => void;
}

export function Checking({ onLoggedIn, onLoggedOut }: Props) {
  const { retrying, busy, now } = useRetry({
    ask: (signal) => api.me(signal),
    onAnswer: onLoggedIn,
    onRefused: (error) => onLoggedOut(error instanceof ApiError ? "" : errorText(error)),
    start: "now",
  });

  if (!retrying) return null;
  return (
    <main className={styles.welcome}>
      <h1>{UNREACHABLE}</h1>
      <p className={styles.lede} role="status">
        {busy ? TRYING_NOW : TRYING_AGAIN}
      </p>
      <div className={styles.buttons}>
        <button
          type="button"
          className={`button primary${busy ? " busy" : ""}`}
          autoFocus
          aria-disabled={busy || undefined}
          onClick={now}
        >
          {busy && <span className="spinner" aria-hidden="true" />}
          Try now
        </button>
      </div>
    </main>
  );
}
