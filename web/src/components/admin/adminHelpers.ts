// Admin pane constants, input parsers, and formatting helpers.

import { GRANTS, whenLabel, type CoreChange, type Grant, type Identity, type QuotaKind } from "../../moot";

/** Polling interval in milliseconds for refreshing the player list while visible. */
export const ADMIN_INTERVAL = 10_000;

/** Maximum minimum-age setting allowed by the server. */
export const MAX_AGE = 21;
/** Maximum message-of-the-day length in characters allowed by the server. */
export const MAX_MOTD = 4000;

/** Parse a minimum-age input (integer 0 to MAX_AGE, where 0 disables the check). */
export function parseAge(text: string): { value: number } | { error: string } {
  const trimmed = text.trim() || "0";
  return /^\d+$/.test(trimmed) && Number(trimmed) <= MAX_AGE
    ? { value: Number(trimmed) }
    : { error: `The minimum age is a whole number of years from 0 to ${MAX_AGE}. Use 0 for none.` };
}

/** Parse a quota input as a non-negative integer, or null when blank (use default). */
export function parseQuota(text: string, kind: QuotaKind = "objects"): { value: number | null } | { error: string } {
  const trimmed = text.trim();
  if (!trimmed) return { value: null };
  return /^\d+$/.test(trimmed) && Number.isSafeInteger(Number(trimmed))
    ? { value: Number(trimmed) }
    : { error: `A quota is a whole number of ${kind}, such as ${kind === "objects" ? 100 : 5}. Leave it empty for the default.` };
}

/** Parse an integer within [min, max], returning `what` as the error message if invalid. */
export function parseWhole(text: string, min: number, max: number, what: string): { value: number } | { error: string } {
  const trimmed = text.trim();
  return /^\d+$/.test(trimmed) && Number(trimmed) >= min && Number(trimmed) <= max
    ? { value: Number(trimmed) }
    : { error: what };
}

/** Maximum required password character classes (lowercase, uppercase, digits, symbols). */
export const MAX_CLASSES = 4;

/** Parse an optional public http(s) URL, returning null when blank. */
export function parseAddress(text: string): { value: string | null } | { error: string } {
  const trimmed = text.trim();
  if (!trimmed) return { value: null };
  try {
    const url = new URL(trimmed);
    if (url.protocol === "https:" || url.protocol === "http:") return { value: trimmed };
  } catch {
    // invalid URL
  }
  return { error: "The public address is a whole URL, such as https://moot.example.org. Leave it empty for none." };
}

/** Normalize and validate the world name (1 to 60 characters, collapsed whitespace). */
export function parseWorldName(text: string): { value: string } | { error: string } {
  const name = text.split(/\s+/).filter(Boolean).join(" ");
  return name && name.length <= 60 ? { value: name } : { error: "The world's name is 1 to 60 characters." };
}

/** Format an external login identity for display in the players table. */
export function identityLabel(identity: Identity): string {
  return identity.username ? `${identity.provider}: ${identity.username}` : identity.provider;
}

/** Grants selectable as defaults for new players (excludes wizard). */
export const NEW_PLAYER_GRANTS: readonly Grant[] = GRANTS.filter((g) => g !== "wizard");

/** Return true if only a wizard may grant or revoke this privilege. */
export const lofty = (grant: string) => grant === "wizard" || grant === "admin";
export const ONLY_WIZARDS = "Only a wizard can give or take the wizard and admin grants.";

/** Return `held` with `grant` toggled, preserving canonical GRANTS order plus any unknown grants. */
export function withGrant(held: readonly string[], grant: Grant, on: boolean): string[] {
  const known = GRANTS.filter((g) => (g === grant ? on : held.includes(g)));
  return [...known, ...held.filter((g) => !(GRANTS as readonly string[]).includes(g))];
}

export const sameGrants = (a: readonly string[], b: readonly string[]) =>
  a.length === b.length && a.every((g) => b.includes(g));

/** Helper copy shown under the core lock switch. */
export const CORE_HINT = "Nobody can change the core's objects while it is locked, not even a wizard.";

/** Format a core lock audit entry (for example, "Unlocked by Merlin, 12 Nov 2026, 14:05"). */
export function coreChangeLabel(change: CoreChange): string {
  const done = change.locked ? "Locked" : "Unlocked";
  return `${done}${change.by ? ` by ${change.by.name}` : ""}, ${whenLabel(change.at)}`;
}

/** Accessible label templates for object and schedule quota controls. */
export const QUOTA_NAMES: Record<QuotaKind, { form: string; field: string; change: string }> = {
  objects: { form: "Quota of", field: "Objects {login} can own", change: "Change the quota of" },
  schedules: {
    form: "Schedule quota of",
    field: "Schedules {login} can keep",
    change: "Change the schedule quota of",
  },
};

