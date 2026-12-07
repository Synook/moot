// HTTP API client, error classes, and URL helpers for Moot's REST gateway.

import { isRecord } from "./format";
import {
  reportsOf,
  type AdminPlayer,
  type AdminSettings,
  type AdminSettingsChange,
  type AuthInfo,
  type CheckResult,
  type CommandList,
  type Connection,
  type Diagnostic,
  type Formatted,
  type Found,
  type Invite,
  type InviteId,
  type InviteProbe,
  type MadeFrom,
  type Me,
  type NewInvite,
  type NewObject,
  type ObjId,
  type ObjectInfo,
  type ObjectsFate,
  type Passkey,
  type PasskeyCredential,
  type PasskeyId,
  type PendingSignup,
  type PlayerDeleted,
  type PlayerUsage,
  type PropInfo,
  type Prototype,
  type QuotaKind,
  type ReportId,
  type SaveResult,
  type Schedule,
  type ScheduleChange,
  type SearchFilter,
  type Task,
  type TaskId,
  type Value,
  type Verb,
  type Version,
} from "./types";

/** Builds the query string for `/api/objects` search, filters, and ancestry constraints. */
function searchQuery(q: string, filters: readonly SearchFilter[], madeFrom: readonly MadeFrom[]): string {
  const narrowed = filters.map((f) => `&filter=${f}`);
  const made = madeFrom.map((m) => `&${m.not ? "not_from" : "from"}=${m.id}`);
  return `q=${encodeURIComponent(q)}${narrowed.join("")}${made.join("")}`;
}

/** HTTP error returned by the API, carrying its status code, message, and parsed JSON body. */
export class ApiError extends Error {
  readonly status: number;
  readonly data: unknown;

  constructor(status: number, message: string, data: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
  }
}

/** Error raised when a request cannot reach the server or is aborted before completing. */
export class NetworkError extends Error {
  constructor() {
    super("Could not reach the server.");
    this.name = "NetworkError";
  }
}

// 502/503/504 indicate a down, starting, or overloaded server or upstream proxy.
const UNREACHABLE_STATUSES = [502, 503, 504];

/** Returns true if `error` indicates a transient network or server-availability failure worth retrying. */
export function unreachable(error: unknown): boolean {
  return error instanceof NetworkError || (error instanceof ApiError && UNREACHABLE_STATUSES.includes(error.status));
}

/** Sends a JSON API request and returns the parsed body; aborts surface as `NetworkError`. */
async function request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const init: RequestInit = { method, credentials: "same-origin", headers: {} };
  if (body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  if (signal) init.signal = signal;
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new NetworkError();
  }
  let data: unknown = undefined;
  if (response.status !== 204) {
    try {
      data = await response.json();
    } catch {
      // Aborted body reads throw here; non-JSON error pages fall through to the status check below.
      if (signal?.aborted) throw new NetworkError();
    }
  }
  if (!response.ok) {
    const error = isRecord(data) && typeof data.error === "string" ? data.error : null;
    throw new ApiError(response.status, error ?? `That did not work. The server answered ${response.status}.`, data);
  }
  return data as T;
}

const objectPath = (id: ObjId) => `/api/objects/${encodeURIComponent(String(id))}`;
const taskPath = (id: TaskId) => `/api/tasks/${encodeURIComponent(String(id))}`;
const verbPath = (id: ObjId, verb: string) => `${objectPath(id)}/verbs/${encodeURIComponent(verb)}`;
const propPath = (id: ObjId, prop: string) => `${objectPath(id)}/props/${encodeURIComponent(prop)}`;

const playerPath = (id: ObjId) => `/api/admin/players/${encodeURIComponent(String(id))}`;
const inboxPath = (id: ObjId) => `/api/inbox/${encodeURIComponent(String(id))}`;

const reportPath = (id: ReportId) => `/api/admin/reports/${encodeURIComponent(String(id))}`;

export const api = {
  /** Fetches the signed-in session (401 if unauthenticated). Accepts an AbortSignal for timeouts. */
  me: (signal?: AbortSignal) => request<Me>("GET", "/api/me", undefined, signal),
  login: (login: string, password: string) => request<Me>("POST", "/api/login", { login, password }),
  /** Creates a password account with optional invite code and consent flag (403 if closed, 400 if consent missing). */
  signup: (login: string, password: string, invite?: string, accept = false) =>
    request<Me>("POST", "/api/signup", {
      login,
      password,
      ...(invite ? { invite } : {}),
      ...(accept ? { accept } : {}),
    }),
  /** Public endpoint checking whether an invite code is valid. */
  invite: (code: string) => request<InviteProbe>("GET", `/api/invite/${encodeURIComponent(code)}`),
  /** Ends the current session (only a 2xx clears the cookie). */
  logout: (signal?: AbortSignal) => request<unknown>("POST", "/api/logout", undefined, signal),
  /** Public endpoint returning world auth capabilities (not rate-limited as a login attempt). */
  auth: () => request<AuthInfo>("GET", "/api/auth"),
  /** Fetches a pending OIDC sign-up waiting for a player name (404 if none). */
  pendingSignup: () => request<PendingSignup>("GET", "/api/signup/oidc"),
  /** Completes a pending OIDC sign-up as `login` (201, logged in). */
  completeSignup: (login: string, invite?: string, accept = false) =>
    request<Me>("POST", "/api/signup/oidc", { login, ...(invite ? { invite } : {}), ...(accept ? { accept } : {}) }),
  /** Unlinks the external OIDC identity (409 if the account has no other sign-in method). */
  unlinkIdentity: () => request<void>("DELETE", "/api/account/identity"),
  /** Sets or changes the account password (`current` is required if a password is already set). */
  setPassword: (password: string, current?: string) =>
    request<void>("PUT", "/api/account/password", current === undefined ? { password } : { password, current }),
  /**
   * Removes the account password (204) and invalidates all other sessions.
   * Requires another sign-in method (409 otherwise) and the current password (400/403).
   */
  removePassword: (current: string) => request<void>("PUT", "/api/account/password", { password: null, current }),
  /** Records acceptance of the current world terms. */
  acceptTerms: () => request<void>("POST", "/api/account/accept", {}),

  /** Requests WebAuthn registration options (base64url binary fields; 409 if at limit or unsupported origin). */
  passkeyRegisterOptions: () =>
    request<{ options: unknown }>("POST", "/api/passkeys/register/options", {}),
  /** Saves a newly created passkey credential under an optional display name (201). */
  registerPasskey: (name: string | undefined, credential: PasskeyCredential) =>
    request<Passkey>("POST", "/api/passkeys/register", name ? { name, credential } : { credential }),
  /** Lists the account's passkeys, oldest first. */
  passkeys: () => request<Passkey[]>("GET", "/api/passkeys"),
  /** Deletes a passkey (409 if it is the last remaining sign-in method). */
  deletePasskey: (id: PasskeyId) => request<void>("DELETE", `/api/passkeys/${encodeURIComponent(String(id))}`),
  /** Requests WebAuthn assertion options for discoverable passkey login (optionally scoped to `login`). */
  passkeyLoginOptions: (login?: string) =>
    request<{ options: unknown }>("POST", "/api/passkeys/login/options", login ? { login } : {}),
  /** Completes passkey sign-in (400 if expired/missing challenge, 401 if unknown, 403 if disabled). */
  passkeyLogin: (credential: PasskeyCredential) => request<Me>("POST", "/api/passkeys/login", { credential }),
  /** Requests WebAuthn registration options for passwordless passkey sign-up; validates login/invite/consent first. */
  passkeySignupOptions: (login: string, invite?: string, accept = false) =>
    request<{ options: unknown }>("POST", "/api/passkeys/signup/options", {
      login,
      ...(invite ? { invite } : {}),
      ...(accept ? { accept } : {}),
    }),
  /** Completes passwordless passkey sign-up (201, logged in). */
  passkeySignup: (credential: PasskeyCredential, name?: string) =>
    request<Me>("POST", "/api/passkeys/signup", name ? { credential, name } : { credential }),
  /** Deletes the signed-in account after login confirmation and optional password check (204). */
  deleteAccount: (confirm: string, objects: ObjectsFate, password?: string) =>
    request<void>(
      "DELETE",
      "/api/account",
      password === undefined ? { confirm, objects } : { confirm, password, objects },
    ),

  /** Searches objects (up to 50 results; exact `#N` match first; 400 on invalid ancestry ID). */
  search: (q: string, filters: readonly SearchFilter[] = [], madeFrom: readonly MadeFrom[] = []) =>
    request<Found[]>("GET", `/api/objects?${searchQuery(q, filters, madeFrom)}`),
  object: (id: ObjId) => request<ObjectInfo>("GET", objectPath(id)),
  /** Creates an object from a prototype (201; 429 if over quota). */
  create: (object: NewObject) => request<ObjectInfo>("POST", "/api/objects", object),
  /** Recycles an object (409 while it still has children). */
  recycle: (id: ObjId) => request<void>("DELETE", objectPath(id)),
  /** Toggles whether other players may create children from this object. */
  setFertile: (id: ObjId, fertile: boolean) => request<unknown>("PATCH", objectPath(id), { fertile }),
  /** Moves an object to `to` (or nowhere if null), using the same rules as `move()`. */
  move: (id: ObjId, to: ObjId | null) => request<ObjectInfo>("POST", `${objectPath(id)}/move`, { to }),
  /** Changes an object's parent, using the same rules as `chparent()`. */
  chparent: (id: ObjId, parent: ObjId | null) =>
    request<ObjectInfo>("POST", `${objectPath(id)}/chparent`, { parent }),
  /** Wizard-only ownership transfer (optionally including owned contents; 403/409/429). */
  chown: (id: ObjId, owner: ObjId, contents = false) =>
    request<ObjectInfo>("PUT", `${objectPath(id)}/owner`, contents ? { owner, contents } : { owner }),
  /** Updates an exit's source room (`from`) and/or destination (`to`), matching `@connect`. */
  connect: (id: ObjId, connection: Connection) => request<ObjectInfo>("POST", `${objectPath(id)}/connect`, connection),
  /** Lists creatable prototypes ordered by child count descending. */
  gallery: () => request<Prototype[]>("GET", "/api/gallery"),

  verb: (id: ObjId, verb: string) => request<Verb>("GET", verbPath(id, verb)),
  version: (id: ObjId, verb: string, version: number) =>
    request<Version>("GET", `${verbPath(id, verb)}/history/${encodeURIComponent(String(version))}`),
  /** Saves verb source and optional commands/inheritance/perms updates. */
  saveVerb: (
    id: ObjId,
    verb: string,
    change: { source: string; commands?: string[]; inherits?: boolean; perms?: string },
  ) => request<SaveResult>("PUT", verbPath(id, verb), change),
  /** Creates a local pass-through override (`return inherited(...)`) for an inherited verb (409/404/403). */
  overrideVerb: (id: ObjId, verb: string) => request<SaveResult>("POST", `${verbPath(id, verb)}/override`, {}),
  /** Updates permissions on a locally defined verb without creating a history version (404 if inherited). */
  setVerb: (id: ObjId, verb: string, change: { perms: string }) => request<Verb>("PATCH", verbPath(id, verb), change),
  deleteVerb: (id: ObjId, verb: string) => request<void>("DELETE", verbPath(id, verb)),
  /** Type-checks verb source without saving, optionally using unsaved command pattern drafts. */
  check: (object: ObjId, verb: string, source: string, draft: { commands?: string[]; inherits?: boolean } = {}) =>
    request<CheckResult>("POST", "/api/check", { object, verb, source, ...draft }),
  /** Formats verb source with Ruff without saving (400 with `line` on syntax error). */
  format: (source: string) => request<Formatted>("POST", "/api/format", { source }),
  /** Fetches a verb's schedule (404 if unscheduled or unsupported; see `noSuchRoute`). */
  schedule: (id: ObjId, verb: string) => request<Schedule>("GET", `${verbPath(id, verb)}/schedule`),
  setSchedule: (id: ObjId, verb: string, change: ScheduleChange) =>
    request<Schedule>("PUT", `${verbPath(id, verb)}/schedule`, change),
  unschedule: (id: ObjId, verb: string) => request<void>("DELETE", `${verbPath(id, verb)}/schedule`),

  prop: (id: ObjId, prop: string) => request<PropInfo>("GET", propPath(id, prop)),
  /** Updates a property's value and optional permissions. */
  setProp: (id: ObjId, prop: string, value: Value, perms?: string) =>
    request<PropInfo>("PUT", propPath(id, prop), perms === undefined ? { value } : { value, perms }),
  addProp: (id: ObjId, prop: { name: string; value: Value; perms: string }) =>
    request<unknown>("POST", `${objectPath(id)}/props`, prop),
  deleteProp: (id: ObjId, prop: string) => request<void>("DELETE", propPath(id, prop)),

  tasks: () => request<Task[]>("GET", "/api/tasks"),
  killTask: (id: TaskId) => request<void>("DELETE", taskPath(id)),

  /** Lists all players with object counts and quotas (admin/wizard only). */
  adminPlayers: () => request<AdminPlayer[]>("GET", "/api/admin/players"),
  /** Sets a player's per-kind quota limit, or null to inherit the world default. */
  setPlayerQuota: (id: ObjId, kind: QuotaKind, limit: number | null) =>
    request<unknown>("PUT", playerPath(id), { quota: { [kind]: limit } }),
  /** Replaces a player's grants (only wizards may grant or revoke `wizard` or `admin`). */
  setPlayerGrants: (id: ObjId, grants: string[]) => request<unknown>("PUT", playerPath(id), { grants }),
  /** Enables or disables a player account, with an optional reason up to `MAX_REASON` chars. */
  setPlayerDisabled: (id: ObjId, disabled: boolean, reason?: string) =>
    request<unknown>(
      "PUT",
      playerPath(id),
      disabled && reason !== undefined ? { disabled, disabled_reason: reason } : { disabled },
    ),
  /** Disconnects a player's active WebSocket sessions (close code 4002) without logging them out. */
  bootPlayer: (id: ObjId) => request<void>("POST", `${playerPath(id)}/boot`),
  /** Deletes a player account and handles owned objects per `objects` fate (409 if protected). */
  deletePlayer: (id: ObjId, objects: ObjectsFate) =>
    request<PlayerDeleted | undefined>("DELETE", playerPath(id), { objects }),
  /** Lists quota usage for currently connected players (404 on older servers). */
  adminUsage: () => request<PlayerUsage[]>("GET", "/api/admin/usage"),
  /** Lists player moderation reports normalized with `reportsOf` (404 if unsupported). */
  reports: () => request<unknown>("GET", "/api/admin/reports").then(reportsOf),
  /** Marks a report resolved with an optional admin note up to `MAX_NOTE` chars. */
  resolveReport: (id: ReportId, note = "") =>
    request<void>("POST", `${reportPath(id)}/resolve`, note.trim() ? { note: note.trim() } : undefined),
  deleteReport: (id: ReportId) => request<void>("DELETE", reportPath(id)),
  adminSettings: () => request<AdminSettings>("GET", "/api/admin/settings"),
  /** Applies a partial update to world settings and returns the updated settings. */
  setAdminSettings: (settings: AdminSettingsChange) =>
    request<AdminSettings>("PUT", "/api/admin/settings", settings),
  invites: () => request<Invite[]>("GET", "/api/admin/invites"),
  createInvite: (invite: NewInvite) => request<Invite>("POST", "/api/admin/invites", invite),
  revokeInvite: (id: InviteId) => request<void>("DELETE", `/api/admin/invites/${encodeURIComponent(String(id))}`),

  /** Fetches available console commands, eval builtins, objects in reach, and online players. */
  commands: () => request<CommandList>("GET", "/api/commands"),

  /** Sends a direct message to player `#id` (201; 400/404/429 on validation or rate limits). */
  sendMessage: (id: ObjId, text: string) => request<unknown>("POST", inboxPath(id), { text }).then(() => undefined),
};

/** Notice shown for locked core objects and verbs. */
export const CORE_LOCKED = "This is part of the locked core. A wizard can unlock the core in the Admin pane.";

/** Public world terms page URL. */
export const TERMS_PATH = "/terms";
/** Account JSON export download URL for the signed-in player. */
export const ACCOUNT_EXPORT = "/api/account/export";
/** Admin JSON export download URL for a specific player. */
export const playerExportPath = (id: ObjId) => `${playerPath(id)}/export`;

/** Full-page navigation endpoint that starts the OIDC login flow and redirects back to `/`. */
export const OIDC_LOGIN = "/auth/oidc/login";

/** Builds the OIDC login URL with optional invite code or account-linking query params. */
export function oidcLoginPath({ invite, link = false }: { invite?: string | null; link?: boolean } = {}): string {
  const query = new URLSearchParams();
  if (invite) query.set("invite", invite);
  if (link) query.set("link", "1");
  const search = query.toString();
  return search ? `${OIDC_LOGIN}?${search}` : OIDC_LOGIN;
}

/** Returns the full shareable invite URL, falling back to `origin` when `invite.url` is unset. */
export function inviteLink(invite: Pick<Invite, "path" | "url">, origin = location.origin): string {
  return invite.url || new URL(invite.path, origin).href;
}

/**
 * Returns true if the server does not implement this route (a plain gateway 404/405 without
 * an API `{"error": ...}` payload). Used to hide newer UI features against older servers.
 */
export function noSuchRoute(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    (error.status === 404 || error.status === 405) &&
    !(isRecord(error.data) && "error" in error.data)
  );
}

/** Extracts the 1-based syntax error line from a 400 `/api/format` refusal, or null. */
export function syntaxErrorLine(error: unknown): number | null {
  if (!(error instanceof ApiError) || error.status !== 400 || !isRecord(error.data)) return null;
  const line = error.data.line;
  return typeof line === "number" && Number.isInteger(line) && line > 0 ? line : null;
}

/** Extracts attached diagnostics from a rejected save response, or null if none. */
export function refusalDiagnostics(error: unknown): Diagnostic[] | null {
  if (error instanceof ApiError && isRecord(error.data) && Array.isArray(error.data.diagnostics)) {
    return error.data.diagnostics as Diagnostic[];
  }
  return null;
}

