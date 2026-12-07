// Root application component managing session lifecycle: initial `/api/me`
// check (retrying while offline), login/OIDC name-step onboarding, `@quit`
// reconnect screen, logout confirmation retry, and the authenticated workspace.
// Also handles `?invite=` codes, OIDC callback query parameters, mobile visual
// viewport tracking, and clearing the guide window name (`forgetGuideTab`).

import { useCallback, useEffect, useState } from "react";
import { followVisualViewport } from "./viewport";
import { Checking } from "./components/auth/Checking";
import { Left } from "./components/auth/Left";
import { LoggingOut } from "./components/auth/LoggingOut";
import { Login } from "./components/auth/Login";
import { NameStep } from "./components/auth/NameStep";
import { Workspace } from "./components/workspace/Workspace";
import { forgetGuideTab, type Me } from "./moot";
import { forgetArrival, readArrival, type Arrival } from "./signin";

type Session =
  | { state: "checking" }
  | { state: "out"; message: string }
  | { state: "left" } // Disconnected via @quit while still logged in.
  | { state: "loggingOut"; failure: unknown } // Logout request did not complete; session cookie may still be active.
  | { state: "in"; me: Me };

/** Query parameter carrying an invitation code in signup links. */
export const INVITE_PARAM = "invite";

/** Reads the initial `?invite=` code from the URL, if present. */
function inviteCode(): string | null {
  const code = new URLSearchParams(location.search).get(INVITE_PARAM)?.trim();
  return code || null;
}

/** Removes `?invite=` from the URL once signed in so reloads do not re-trigger signup. */
function forgetInvite(): void {
  const url = new URL(location.href);
  if (!url.searchParams.has(INVITE_PARAM)) return;
  url.searchParams.delete(INVITE_PARAM);
  history.replaceState(history.state, "", url.pathname + url.search + url.hash);
}

export function App() {
  const [session, setSession] = useState<Session>({ state: "checking" });
  const [invite, setInvite] = useState(inviteCode);
  // OIDC callback state read once on mount and cleared once surfaced.
  const [arrival, setArrival] = useState<Arrival | null>(() => readArrival());

  useEffect(() => forgetArrival(arrival), [arrival]);
  useEffect(() => followVisualViewport(), []);
  useEffect(() => forgetGuideTab(), []);

  /** Enters the workspace and clears any consumed invite code. */
  const enter = useCallback((me: Me) => {
    forgetInvite();
    setInvite(null);
    setSession({ state: "in", me });
  }, []);

  /** Enters the workspace after Login or NameStep has already consumed `arrival`. */
  const signedIn = useCallback(
    (me: Me) => {
      setArrival(null);
      enter(me);
    },
    [enter],
  );

  /** Transitions from initial check to Login while preserving `arrival` for Login/NameStep. */
  const notLoggedIn = useCallback((message: string) => setSession({ state: "out", message }), []);

  /** Transitions to Login and clears any prior `arrival` state. */
  const leave = useCallback((message: string) => {
    setArrival(null);
    setSession({ state: "out", message });
  }, []);

  /** Transitions to the `@quit` screen (still authenticated) and clears `arrival`. */
  const left = useCallback(() => {
    setArrival(null);
    setSession({ state: "left" });
  }, []);

  /** Transitions to the unconfirmed-logout retry screen and clears `arrival`. */
  const stillLoggedIn = useCallback((failure: unknown) => {
    setArrival(null);
    setSession({ state: "loggingOut", failure });
  }, []);

  if (session.state === "checking") return <Checking onLoggedIn={enter} onLoggedOut={notLoggedIn} />;
  if (session.state === "left")
    return <Left onConnected={enter} onLoggedOut={leave} onStillLoggedIn={stillLoggedIn} />;
  if (session.state === "loggingOut")
    return <LoggingOut failure={session.failure} onLoggedOut={() => leave("")} onStay={left} />;
  if (session.state === "out") {
    if (arrival?.kind === "signup") return <NameStep onLoggedIn={signedIn} onBack={leave} />;
    return <Login message={session.message} invite={invite} arrival={arrival} onLoggedIn={signedIn} />;
  }
  return (
    <Workspace
      key={session.me.player}
      me={session.me}
      arrival={arrival?.kind === "signup" ? null : arrival}
      onLoggedOut={leave}
      onLeft={left}
      onStillLoggedIn={stillLoggedIn}
    />
  );
}
