// Fallback screen when logout fails to reach the server, retrying until the server
// confirms cookie clearance so the player is never misled about session state.

import { useState } from "react";
import { api, errorText, unreachable } from "../../moot";
import { STILL_LOGGED_IN } from "./Left";
import styles from "./Login.module.css";
import { useRetry } from "../common/useRetry";

/** Status copy shown while waiting to retry an unreachable logout. */
export const LOGGING_OUT_AGAIN = "Moot can't be reached yet, so this page keeps trying to log you out.";
/** Status copy shown while a logout attempt is in flight (Stay logged in is ignored during this window). */
export const LOGGING_OUT_NOW = "Trying to log you out now. Wait for this try to end before you stay logged in.";

/** Format a non-network server error from `api.logout`. */
export const logoutProblem = (error: unknown) => `Could not log out: ${errorText(error)}`;

interface Props {
  /** Initial logout failure (network error or server refusal) that opened this screen. */
  failure: unknown;
  /** Called once the server confirms logout. */
  onLoggedOut: () => void;
  /** Called when the player cancels logout retries and chooses to stay logged in. */
  onStay: () => void;
}

export function LoggingOut({ failure, onLoggedOut, onStay }: Props) {
  // Capture the initial retry mode once so prop updates do not reset useRetry's effect.
  const [start] = useState<"waiting" | "idle">(() => (unreachable(failure) ? "waiting" : "idle"));
  const [problem, setProblem] = useState<string | null>(() => (start === "idle" ? logoutProblem(failure) : null));
  const loggingOut = useRetry({
    ask: (signal) => api.logout(signal),
    onAnswer: () => onLoggedOut(),
    onRefused: (error) => setProblem(logoutProblem(error)),
    start,
  });

  function tryNow() {
    setProblem(null);
    loggingOut.now();
  }

  function stay() {
    // Check live hook state rather than the rendered `busy` flag to avoid racing a newly started retry.
    if (loggingOut.stopUnlessBusy()) onStay();
  }

  const { busy, retrying } = loggingOut;
  const status = busy ? LOGGING_OUT_NOW : retrying ? LOGGING_OUT_AGAIN : null;
  return (
    <main className={styles.welcome}>
      <h1>{STILL_LOGGED_IN}</h1>
      {status && (
        <p className={styles.lede} role="status">
          {status}
        </p>
      )}
      <div className={styles.buttons}>
        <button
          type="button"
          className={`button primary${busy ? " busy" : ""}`}
          autoFocus
          aria-disabled={busy || undefined}
          onClick={tryNow}
        >
          {busy && <span className="spinner" aria-hidden="true" />}
          Try now
        </button>
        <button type="button" className="button" aria-disabled={busy || undefined} onClick={stay}>
          Stay logged in
        </button>
      </div>
      {problem && (
        <p className={styles.error} role="alert">
          {problem}
        </p>
      )}
    </main>
  );
}
