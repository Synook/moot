// Post-`@quit` screen: the player left the world while keeping an active session,
// offering one-click reconnect or explicit logout.

import { useState } from "react";
import { api, ApiError, errorText, type Me } from "../../moot";
import styles from "./Login.module.css";
import { useRetry, withTimeLimit } from "../common/useRetry";
import { LOGGED_OUT } from "../workspace/Workspace";

/** Screen heading shown after `@quit`. */
export const LEFT = "You left the world.";
/** Subtitle indicating the session cookie is still active. */
export const STILL_LOGGED_IN = "You are still logged in.";
/** Status text shown while automatic reconnect retries wait in backoff. */
export const CONNECTING_AGAIN =
  "Moot can't be reached yet. This page keeps trying to connect again, so you can wait here.";
/** Status text shown while a reconnect attempt is in flight. */
export const CONNECTING_NOW = "Trying to connect again now.";

interface Props {
  /** Called with session info when reconnecting succeeds. */
  onConnected: (me: Me) => void;
  /** Called with an optional status message when returning to the login screen. */
  onLoggedOut: (message: string) => void;
  /** Called when logout fails to confirm with the server, leaving the session active. */
  onStillLoggedIn: (failure: unknown) => void;
}

export function Left({ onConnected, onLoggedOut, onStillLoggedIn }: Props) {
  const [loggingOut, setLoggingOut] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const connecting = useRetry({
    ask: (signal) => api.me(signal),
    onAnswer: onConnected,
    onRefused: (error) => {
      if (error instanceof ApiError && error.status === 401) onLoggedOut(LOGGED_OUT);
      else setProblem(`Could not connect again: ${errorText(error)}`);
    },
    start: "idle",
  });

  function connect() {
    setProblem(null);
    connecting.now();
  }

  async function logOut() {
    connecting.stop();
    setLoggingOut(true);
    try {
      await withTimeLimit((signal) => api.logout(signal));
    } catch (error) {
      onStillLoggedIn(error);
      return;
    }
    onLoggedOut("");
  }

  const { busy, retrying } = connecting;
  const status = busy ? CONNECTING_NOW : retrying ? CONNECTING_AGAIN : null;
  return (
    <main className={styles.welcome}>
      <h1>{LEFT}</h1>
      <p className={styles.lede}>{STILL_LOGGED_IN}</p>
      <div className={styles.buttons}>
        <button
          type="button"
          className={`button primary${busy ? " busy" : ""}`}
          autoFocus
          aria-disabled={busy || undefined}
          disabled={loggingOut}
          onClick={connect}
        >
          {busy && <span className="spinner" aria-hidden="true" />}
          Connect again
        </button>
        <button type="button" className="button" disabled={loggingOut} onClick={() => void logOut()}>
          Log out
        </button>
      </div>
      {status && (
        <p className={styles.hint} role="status">
          {status}
        </p>
      )}
      {problem && (
        <p className={styles.error} role="alert">
          {problem}
        </p>
      )}
    </main>
  );
}
