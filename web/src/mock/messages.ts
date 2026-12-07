// Mock server player-facing refusal strings, password rules, and passkey helpers.

import type { Consent, ObjId, PasswordRules } from "../moot";


export const MOCK_PASSWORD = "mock password";
/** World name returned by invite probes (matches the first room name, as on the server). */
export const MOCK_WORLD = "The First Room";
/** Mock Moot version string (without a leading "v"). */
export const MOCK_VERSION = "0.1.4";
/** Default invite code seeded by the mock (three sign-ups, valid for one week). */
export const MOCK_INVITE = "garden-gate";
/** Refusal message when sign-up is closed or an invite cannot be used. */
export const SIGNUP_CLOSED = "Sign-up is closed. Ask a wizard for an account.";
export const INVITE_UNKNOWN = "This world doesn't know that invite. Ask for another.";
export const INVITE_EXPIRED = "That invite has expired. Ask for another.";
export const INVITE_SPENT = "That invite is used up. Ask for another.";
export const ONLY_ADMINS = "Only a wizard or an admin can do that.";
export const NOT_PROGRAMMER = "Only a programmer can evaluate code.";
/** Hint returned when a `;` eval line starts with `#N` (which Python parses as a comment). */
export const commentOnly = (n: number) =>
  `#${n} starts a comment in Python, so the line did nothing. Write Obj(${n}) instead.`;
/** Editing API refusal when a player without the programmer grant tries to edit verbs. */
export const notProgrammer = (who: ObjId) =>
  `#${who} needs the programmer grant to add or change verbs. A wizard or an admin can give it.`;
/** Time limit for finishing an OIDC sign-up after provider redirect (matches the gateway). */
export const FLOW_MS = 10 * 60_000;
/** Refusal (`UNLINK_LAST`) when unlinking an OIDC provider with no other login method configured. */
export const SET_PASSWORD_FIRST = "Set a password or add a passkey first. Otherwise you can't log in.";
export const WRONG_CURRENT = "That is not your current password.";
export const GIVE_CURRENT = "Enter your current password too.";
/** Refusal (`REMOVE_LAST`) when removing the password on an account with no passkeys. */
export const REMOVE_LAST = "Add a passkey first. Otherwise you can't log in.";
export const signInFirst = (provider: string) =>
  `Log in with ${provider} first. A sign-up waits ${FLOW_MS / 60_000} minutes at most.`;
export const noPassword = (provider: string) => `That account has no password. Log in with ${provider}.`;
export const oidcOnlySignup = (provider: string) =>
  `This world has no password accounts. Sign up with ${provider}.`;
export const ONLY_WIZARDS_GRANT = "Only a wizard can give or take the wizard and admin grants.";
/** Refusal when a non-wizard tries to change new-player defaults. */
export const ONLY_WIZARDS_NEW_PLAYERS = "Only a wizard can change what new players are made from and start with.";
/** Validation message for malformed exit connection requests. */
export const CONNECT_HOW =
  'Connect an exit with {"from": id, "to": id}, or either alone. {"from": null} alone makes it lead from no room.';
/** Property name listing a room's exits (protected from non-wizard writes). */
export const EXITS = "exits";

/** Reverse directions used when digging return exits (matches core `sys.opposites`; fallback is "back"). */
export const OPPOSITES: Record<string, string> = {
  north: "south",
  south: "north",
  east: "west",
  west: "east",
  northeast: "southwest",
  southwest: "northeast",
  northwest: "southeast",
  southeast: "northwest",
  up: "down",
  down: "up",
  in: "out",
  out: "in",
};
export const exitsNotWritten = (room: string) =>
  `You can't write the exits of ${room}. Use its add_exit and remove_exit, or an exit's From in the client.`;
/** Refusal when sign-up omits `accept` while age or terms consent is required. */
export const acceptFirst = ({ min_age, terms }: Consent) =>
  min_age && terms
    ? `You must be at least ${min_age} and accept the terms to sign up.`
    : min_age
      ? `You must be at least ${min_age} to sign up.`
      : "You must accept the terms to sign up.";
/** Refusal when a player sends a command before accepting updated terms. */
export const ACCEPT_TERMS = "The terms have changed. Read and accept them to go on.";
/** Farewell message sent when a player disconnects via `@quit`. */
export const QUIT = "Goodbye.";
/** Default response to the `help` command. */
export const MOCK_HELP = "You can look, talk, go through an exit and @examine a thing.";
export const ACCOUNT_DISABLED = "This account is disabled.";
/** Validation message returned by `@pronouns` for invalid input. */
export const PRONOUNS_ARE =
  "Pronouns are she, he, they or it. Or give five words with / between, such as ze/zir/zir/zirs/zirself. " +
  "Each is 20 letters at most.";
export const CONFIRM_LOGIN = "Type the account's login to confirm.";
export const NOT_YOURSELF = "Delete your own account from your account menu, not here.";
/** Default password rules when the world has no custom policy. */
export const MOCK_PASSWORD_RULES: PasswordRules = { min_length: 10, classes: 0 };
/** Format password rules as the server's human-readable refusal text. */
export const mockRuleText = ({ min_length, classes }: PasswordRules) =>
  `At least ${min_length} characters${classes ? `, with ${classes} of: lowercase, uppercase, digits, symbols` : ""}.`;
/** Format a minimum-length password refusal using the current or legacy rule text. */
export const passwordTooShort = (min: number) => mockRuleText({ min_length: min, classes: 0 });
export const OLD_PASSWORD_REFUSAL = "A password is 8 to 1024 characters.";
// Passkey route refusal messages matching `moot.gateway.passkeys`.
export const PASSKEY_UNKNOWN = "This passkey is unknown here.";
export const PASSKEY_NOT_THEIRS = "This passkey is for another account.";
export const NO_CEREMONY = "Logging in took too long. Start again and finish within 5 minutes.";
export const REGISTER_EXPIRED = "Adding the passkey took too long. Start again and finish within 5 minutes.";
export const NOT_REGISTERED = "Adding this passkey failed. Try again.";
export const REGISTERED_ALREADY = "This passkey is already added here.";
export const LOGGED_IN = "You are logged in already. Log out to sign up.";
/** Refusals for expired passkey sign-up ceremonies and invalid passkey names. */
export const NO_SIGNUP_CEREMONY = "Signing up took too long. Start again and finish within 5 minutes.";
export const PASSKEY_NAME_RULE = "A passkey's name is up to 60 characters, with no control characters.";

/** Normalize a passkey name by collapsing whitespace (empty string uses default "Passkey"); returns `null` if invalid. */
export function passkeyName(b: Record<string, unknown>): string | null {
  const name = typeof b.name === "string" ? b.name.split(/\s+/).filter(Boolean).join(" ") : "";
  return ("name" in b && b.name !== null && typeof b.name !== "string") || name.length > 60 ? null : name;
}

/** Refusals for removing the last login method or exceeding the passkey limit. */
export const LAST_WAY_IN = "This is your only way to log in. Set a password or add another passkey first.";
export const MAX_PASSKEYS = 20;
export const TOO_MANY_PASSKEYS = `You have ${MAX_PASSKEYS} passkeys, the most allowed. Delete one first.`;
/** Default scheduled-task limit for non-wizards without an explicit quota. */
export const MOCK_SCHEDULE_LIMIT = 10;
/** Maximum configurable minimum-age requirement for sign-up. */
export const MAX_AGE = 21;

/** Player-facing refusal and empty-state strings for mail and reporting (`moot.world.messages`). */
export const WRITE_SOMETHING = "Write something to send.";
export const NOT_TO_YOURSELF = "You can't send yourself a message.";
export const messageTooLong = (most: number, length: number) =>
  `A message is ${most.toLocaleString("en-US")} characters at most, not ${length.toLocaleString("en-US")}.`;
export const tooManyMessages = (perHour: number) =>
  `You can send ${perHour} messages an hour. Try again in 12 minutes.`;
export const inboxFull = (name: string) => `${name}'s inbox is full of new messages. Try again later.`;
export const notAPlayer = (id: ObjId) => `#${id} is not a player.`;
export const noSuchMessage = (number: number) => `There is no message ${number} in your inbox.`;
export const reportOwnMessage = (number: number) =>
  `Message ${number} is yours. You can report a message someone sent you.`;
export const REPORT_AGAIN_SOON = "You can report once a minute. Try again in 42 seconds.";
export const NO_NEW_MESSAGES = "You have no new messages. Type @inbox to list your conversations.";
export const INBOX_EMPTY = "Your inbox is empty.";
export const NOBODY_TO_REPLY = "No one has sent you a message yet.";
export const noMessagesWith = (name: string, before?: number) =>
  `You have no messages with ${name}${before === undefined ? "" : ` before message ${before}`}.`;
export const noPlayerCalled = (words: string) => `There is no player called ${words}.`;
export const noteTooLong = (length: number) => `A note is 500 characters at most, not ${length}.`;
/** Sign-up refusals for duplicate or look-alike player names. */
export const NAME_TAKEN = "Another player has that name. Choose another login.";
export const lookAlikeRefusal = (name: string) => `That name looks like ${name}, another player. Choose another login.`;
/** Sign-up refusal when the per-IP daily account limit is reached without an invite. */
export const TOO_MANY_ACCOUNTS =
  "Too many accounts were made from here today. Come back tomorrow or ask a wizard for an invite.";
export const MAX_REASON = 200;
/** Grant names in the canonical order returned by the server. */
export const GRANT_NAMES = ["wizard", "admin", "programmer"];


/** Encode bytes as unpadded base64url for WebAuthn fields. */
export function mockBase64url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** Decode a base64url string into bytes. */
export function mockBytes(text: string): Uint8Array {
  const base64 = text.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(base64 + "=".repeat((4 - (base64.length % 4)) % 4));
  return Uint8Array.from(binary, (c) => c.charCodeAt(0));
}

/** Stored mock passkey record (timestamps in epoch milliseconds). */
export interface MockPasskey {
  id: number;
  login: string;
  credential: string;
  name: string;
  created: number;
  lastUsed: number | null;
  transports: string[];
}

/** Count how many character classes appear in a password (lowercase, uppercase, digits, symbols). */
export function passwordClasses(password: string): number {
  return [/[a-z]/, /[A-Z]/, /[0-9]/, /[^A-Za-z0-9]/].filter((kind) => kind.test(password)).length;
}
/** Pluralize an object count for quota refusal messages ("1 object", "3 objects"). */
export const objectsLabel = (n: number): string => `${n} ${n === 1 ? "object" : "objects"}`;

