// Parses and formats OIDC callback query parameters (`?linked=1`,
// `?signup=oidc`, `?error=...`) redirected from `moot.gateway.signin`.
// Read once on page load (`readArrival`) and stripped from the URL
// (`forgetArrival`) so reloads do not replay the arrival state.

/** Error codes returned by the OIDC callback; unknown values map to `oidc`. */
export type SignInError =
  | "signup-closed"
  | "invite"
  | "identity-taken"
  | "already-linked"
  | "rate-limited"
  | "disabled"
  | "oidc";

const ERRORS: readonly SignInError[] = [
  "signup-closed",
  "invite",
  "identity-taken",
  "already-linked",
  "rate-limited",
  "disabled",
  "oidc",
];

/** Parsed OIDC callback result from the page URL. */
export type Arrival =
  | { kind: "signup" }
  | { kind: "linked" }
  /** Optional rejected invite code accompanying `error=invite`. */
  | { kind: "error"; error: SignInError; invite: string | null };

/** Query parameters consumed and cleared by `forgetArrival`. */
const PARAMS = ["error", "linked", "signup"];

export function readArrival(search: string = location.search): Arrival | null {
  const query = new URLSearchParams(search);
  const error = query.get("error");
  if (error !== null) {
    const known = (ERRORS as readonly string[]).includes(error) ? (error as SignInError) : "oidc";
    return { kind: "error", error: known, invite: known === "invite" ? query.get("invite")?.trim() || null : null };
  }
  if (query.get("linked") === "1") return { kind: "linked" };
  if (query.get("signup") === "oidc") return { kind: "signup" };
  return null;
}

/** Strips OIDC arrival parameters from the URL (including `invite` after `error=invite`). */
export function forgetArrival(arrival: Arrival | null): void {
  const url = new URL(location.href);
  const params = arrival?.kind === "error" && arrival.error === "invite" ? [...PARAMS, "invite"] : PARAMS;
  const before = url.search;
  for (const p of params) url.searchParams.delete(p);
  if (url.search !== before) history.replaceState(history.state, "", url.pathname + url.search + url.hash);
}

/** Message shown when an OIDC callback fails with `error=disabled`. */
export const DISABLED_ACCOUNT = "This account is disabled.";

/** Fallback provider label when the OIDC provider name is unknown. */
export const SOME_PROVIDER = "the provider";

/** Returns player-facing error copy for an OIDC callback error (for `invite`, prefer `inviteRefusal`). */
export function signInErrorText(error: SignInError, provider: string = SOME_PROVIDER): string {
  switch (error) {
    case "signup-closed":
      return `No player here logs in with that account at ${provider}. Sign-up is closed, so ask a wizard for an invite.`;
    case "invite":
      return inviteRefusal("unknown");
    case "identity-taken":
      return `That account at ${provider} already logs in to another player here.`;
    case "already-linked":
      return `This account is already linked to another account at ${provider}. Unlink that one first.`;
    case "rate-limited":
      return "Too many attempts to log in. Wait a minute, then try again.";
    case "disabled":
      return DISABLED_ACCOUNT;
    case "oidc":
      return `Logging in with ${provider} did not work. Try again.`;
  }
}

/** Returns player-facing error copy for a rejected invite based on `GET /api/invite/CODE`. */
export function inviteRefusal(probe: "bad" | "good" | "no-code" | "unknown"): string {
  switch (probe) {
    case "bad":
      return "That invite no longer works. It is used up, expired or revoked. Ask for another.";
    case "good":
      return "Signing up with that invite did not work. Try again.";
    case "no-code":
      return "That invite link is incomplete. Ask for it again.";
    case "unknown":
      return "That invite no longer works.";
  }
}

/** Returns confirmation text after linking an OIDC identity. */
export function linkedText(provider: string = SOME_PROVIDER): string {
  return `Linked. You can log in with ${provider} now.`;
}
