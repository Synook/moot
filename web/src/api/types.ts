// Core HTTP and WebSocket domain types, constants, and response normalizers.

import { isRecord, list, objectId, toRef } from "./format";

export type ObjId = number;

/** Object reference by ID and display name. */
export interface Ref {
  id: ObjId;
  name: string;
}

/**
 * Attribution chain for third-party output (text, room cards, or `fail()` messages).
 * Lists unique non-wizard, non-self owners from the call stack (nearest first) or the task
 * initiator (e.g. say/page sender). Never empty when present.
 */
export type Via = Ref[];

export type PartKind = "player" | "thing" | "exit" | "room";
export const PART_KINDS: readonly PartKind[] = ["player", "thing", "exit", "room"];

/**
 * Server-verified object reference embedded in console output (`Part`).
 * When `words` is set, the part renders as a custom-label link rather than an object name chip.
 * `status` (players) and `owner` (things) are populated only on room and inbox cards.
 */
export interface NamePart {
  id: ObjId;
  name: string;
  kind: PartKind;
  words?: string;
  status?: PlayerStatus;
  owner?: Ref;
}

/** Segment of rich console text: plain string or an embedded object reference (`NamePart`). */
export type Part = string | NamePart;

/** Returns the visible text for a `Part` (plain string, link label, or object name). */
export function partText(part: Part): string {
  return typeof part === "string" ? part : (part.words ?? part.name);
}

/** Sandbox property value: JSON primitives/containers plus wire object refs (`{"__obj__": id}`). */
export type Value = null | boolean | number | string | Value[] | { [key: string]: Value };

/** Quota usage and limit (`limit: null` means unlimited). */
export interface Allowance {
  used: number;
  limit: number | null;
}

/** Player quota snapshot returned by `GET /api/me` and `quota` WebSocket events. */
export interface Quota {
  objects: Allowance;
  tasks: Allowance;
  schedules?: Allowance;
}

export type Grant = "programmer" | "admin" | "wizard";
/** Grants in display order for admin forms. */
export const GRANTS: readonly Grant[] = ["programmer", "admin", "wizard"];

export interface Me {
  login: string;
  player: ObjId;
  name: string;
  /** Omitted by older servers (null `quota` means unknown). */
  wizard?: boolean;
  quota?: Quota | null;
  /** Assigned grant names (omitted by older servers). */
  grants?: string[];
  /** Linked external OIDC identity, or null (omitted by servers without OIDC). */
  identity?: Identity | null;
  /** True if the account has a password set. */
  has_password?: boolean;
  /** Terms acceptance state (omitted by servers without consent/account-export support). */
  consent?: Accepted | null;
  /** Count of unresolved moderation reports (admins and wizards only). */
  open_reports?: number;
  status?: PlayerStatus;
  /** Number of registered passkeys (omitted by servers without passkey support). */
  passkeys?: number;
}

export interface Accepted {
  accepted_at: When | null;
  terms_changed: boolean;
}

/** Sign-up consent requirements (`min_age: 0` disables the age check). */
export interface Consent {
  min_age: number;
  terms: boolean;
}

/** Returns true if sign-up requires either a minimum age or terms acceptance. */
export function asksConsent(consent: Consent | null | undefined): consent is Consent {
  return !!consent && ((consent.min_age ?? 0) > 0 || consent.terms === true);
}

export interface Identity {
  provider: string;
  username: string | null;
}

/**
 * Public world authentication capabilities from `GET /api/auth`.
 * `password: false` (`--oidc-only`) disables password sign-up, though existing password accounts can still log in.
 */
export interface AuthInfo {
  world: string;
  password: boolean;
  oidc: { name: string } | null;
  signup: boolean;
  /** Sign-up consent requirements, or null if none (omitted by older servers). */
  consent?: Consent | null;
  /** Server version or image tag (e.g. `v0.1.4` or `dev`). */
  version?: string;
  /** True if the origin supports WebAuthn passkeys (HTTPS or localhost). */
  passkeys?: boolean;
  /** Password complexity rules (falls back to `OLD_PASSWORD_RULES` on older servers). */
  password_rules?: PasswordRules;
}

/** Password validation policy: minimum length and required character classes (0–4). */
export interface PasswordRules {
  min_length: number;
  classes: number;
}

/** Fallback password policy for servers that do not advertise `password_rules`. */
export const OLD_PASSWORD_RULES: PasswordRules = { min_length: 8, classes: 0 };

/** Character class names matching the server's password validation messages. */
export const PASSWORD_CLASSES = ["lowercase", "uppercase", "digits", "symbols"] as const;

/** Formats password requirements for form hints, matching server validation copy. */
export function passwordRule(rules: PasswordRules | null | undefined): string {
  const said = rules && Number.isInteger(rules.min_length) && rules.min_length > 0 ? rules : OLD_PASSWORD_RULES;
  const least = `At least ${said.min_length} characters`;
  const classes = Number.isInteger(said.classes) ? Math.min(Math.max(said.classes, 0), PASSWORD_CLASSES.length) : 0;
  return classes > 0 ? `${least}, with ${classes} of: ${PASSWORD_CLASSES.join(", ")}.` : `${least}.`;
}

/** Formats a server version as `"Moot v0.1.4"` (adding `"v"` before digits), or null if empty. */
export function versionLabel(version: string | null | undefined): string | null {
  const said = typeof version === "string" ? version.trim() : "";
  if (!said) return null;
  return `Moot ${/^\d/.test(said) ? `v${said}` : said}`;
}

/** Pending OIDC sign-up waiting for the user to choose a login name (`expires_at` in epoch seconds). */
export interface PendingSignup {
  provider: string;
  username: string | null;
  login: string | null;
  invite: string | null;
  expires_at: number;
}

/** Returns true if the player has admin or wizard privileges. */
export function administers(me: Pick<Me, "wizard" | "grants">): boolean {
  return me.wizard === true || (me.grants ?? []).some((g) => g === "admin" || g === "wizard");
}

/** Supported declared property types (mirrors `DECLARED_TYPES` in `moot/world/editing.py`). */
export const DECLARED_TYPES = ["str", "text", "int", "float", "bool", "list", "dict", "obj"] as const;
export type DeclaredType = (typeof DECLARED_TYPES)[number];

export function isDeclaredType(type: unknown): type is DeclaredType {
  return typeof type === "string" && (DECLARED_TYPES as readonly string[]).includes(type);
}

/** Property name holding prototype field declarations (`{ name: { type, description, default? } }`). */
export const DECLARATIONS = "declarations";

const PYTHON_KEYWORDS = new Set(
  "False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield".split(
    " ",
  ),
);

/** Returns true if `name` is a valid declarable property name (Python identifier, not a keyword or `id`). */
export function isDeclarableName(name: string): boolean {
  return /^[\p{L}_][\p{L}\p{N}_]*$/u.test(name) && !PYTHON_KEYWORDS.has(name) && name !== "id";
}

export interface Declaration {
  type: DeclaredType;
  description: string;
}

export interface DeclaredField extends Declaration {
  name: string;
  default?: Value;
}

/** Prototype entry shown in the gallery and object-creation form. */
export interface Prototype {
  id: ObjId;
  name: string;
  description: string;
  declared: DeclaredField[];
  owner: Ref;
  children?: number;
  fertile?: boolean;
  can_create?: boolean;
  /** True for rooms and the generic room prototype (new instances start nowhere). */
  room?: boolean;
}

/** Placement destination for a newly created object. */
export type Where = "inventory" | "here" | "nowhere";

export interface NewObject {
  parent: ObjId;
  name: string;
  where: Where;
  props?: Record<string, Value>;
}

export type TaskKind = "suspended" | "forked" | "schedule";
export type TaskId = number | string;

/** Queued task (suspended/forked with `resume_at`) or recurring schedule (`next_run`, `every`/`cron`). */
export interface Task {
  id: TaskId;
  kind: TaskKind;
  object: Ref;
  verb: string;
  owner: Ref;
  resume_at?: When | null;
  next_run?: When | null;
  enabled?: boolean;
  failures?: number;
  every?: number | null;
  cron?: string | null;
}

/** Object search result item returned by `GET /api/objects`. */
export interface Found {
  id: ObjId;
  name: string;
  location: Ref | null;
  owner?: Ref;
  fertile?: boolean;
  can_create?: boolean;
  children?: number;
}

export type SearchFilter = "creatable" | "mine";

/** Ancestry filter for object search (`from=id` or `not_from=id`). */
export interface MadeFrom {
  id: ObjId;
  not?: boolean;
}

export interface PropInfo {
  name: string;
  value?: Value; // omitted when not readable
  owner: Ref;
  perms: string;
  defined_on: ObjId;
  readable: boolean;
  writable: boolean;
  /** True when the object belongs to the locked core (`ObjectInfo.locked`). */
  locked?: boolean;
  /** Prototype declaration metadata, or null if undeclared. */
  declared?: (Declaration & { default?: Value }) | null;
}

export interface VerbInfo {
  name: string;
  owner: Ref;
  perms: string;
  /** Active command patterns (own or inherited). */
  commands: string[];
  /** True if command patterns are inherited from an ancestor verb. */
  inherits?: boolean;
  /** Ancestor object supplying inherited command patterns, or null. */
  commands_from?: Ref | null;
  defined_on: ObjId;
  readable: boolean;
  editable: boolean;
}

/** Sorts verbs case-insensitively by name (stable) to match newer server ordering against older servers. */
export function verbsByName(verbs: readonly VerbInfo[]): VerbInfo[] {
  return [...verbs].sort((a, b) => {
    const [x, y] = [a.name.toLowerCase(), b.name.toLowerCase()];
    return x < y ? -1 : x > y ? 1 : 0;
  });
}

export interface ObjectInfo {
  id: ObjId;
  name: string;
  parent: Ref | null;
  owner: Ref;
  location: Ref | null;
  contents: Ref[];
  children: Ref[];
  fertile: boolean;
  can_create?: boolean;
  wizard: boolean;
  /** True when the object belongs to the locked core and cannot be modified even by wizards. */
  locked?: boolean;
  /** Named `sys` ancestor kinds, nearest first (excluding root), e.g. `["locked_door", "exit"]`. */
  kinds?: string[];
  /** True for rooms and the generic room prototype. */
  room?: boolean;
  props: PropInfo[];
  verbs: VerbInfo[];
  /** Declared property names in prototype declaration order. */
  declared?: string[];
}

/** Returns true if the object inherits from `sys.exit`. */
export function isExit(info: Pick<ObjectInfo, "kinds">): boolean {
  return (info.kinds ?? []).includes("exit");
}

/** Exit connection update payload (`from: null` detaches from its current room; omit either field to keep it). */
export type Connection = { from: ObjId | null; to?: ObjId } | { from?: ObjId | null; to: ObjId };

export type Author = Ref | ObjId | string | null;
/** Timestamp encoded as an ISO string or Unix epoch seconds. */
export type When = string | number;

export interface HistoryEntry {
  version: number;
  author: Author;
  saved_at: When;
}

export interface Verb {
  source: string;
  /** Active command patterns (own or inherited). */
  commands: string[];
  /** True if command patterns are inherited from the nearest ancestor defining its own patterns. */
  inherits?: boolean;
  /** Ancestor supplying inherited command patterns, or null. */
  commands_from?: Ref | null;
  /** Command patterns that would be inherited if `inherits` is enabled; null if not overriding. */
  inheritable?: { commands: string[]; from: Ref | null } | null;
  owner: Ref | ObjId;
  perms: string;
  defined_on: ObjId;
  /** True when the defining object is part of the locked core. */
  locked?: boolean;
  editable: boolean;
  /**
   * True if the player may delete this locally defined verb (owner of verb or object, or wizard).
   * Older servers omit this field, falling back to `editable`.
   */
  deletable?: boolean;
  /** Nearest overridden ancestor verb metadata (including generated pass-through stub), or null. */
  overrides?: Overridden | null;
  history: HistoryEntry[];
}

export interface Overridden {
  object: Ref;
  readable: boolean;
  pass_through: string | null;
}

export interface Version {
  version: number;
  source: string;
  author: Author;
  saved_at: When;
}

export type Severity = "error" | "warning" | "info" | "hint";

/** Type-checker diagnostic with 1-based line numbers and 1-based Unicode code-point columns. */
export interface Diagnostic {
  line: number;
  col: number;
  end_line?: number | null;
  end_col?: number | null;
  message: string;
  severity: Severity;
  code?: string | null;
}

/** Normalizes checker severity aliases (`"warn"`, `"information"`); unknown values default to `"error"`. */
export function severity(value: unknown): Severity {
  switch (value) {
    case "warning":
    case "warn":
      return "warning";
    case "info":
    case "information":
      return "info";
    case "hint":
      return "hint";
    default:
      return "error";
  }
}

/** Summarizes diagnostic counts (e.g. "2 errors and 1 warning", or "no problems"). */
export function countLabel(diagnostics: readonly Diagnostic[]): string {
  const errors = diagnostics.filter((d) => severity(d.severity) === "error").length;
  const warnings = diagnostics.filter((d) => severity(d.severity) === "warning").length;
  const others = diagnostics.length - errors - warnings;
  const parts = [
    errors && `${errors} ${errors === 1 ? "error" : "errors"}`,
    warnings && `${warnings} ${warnings === 1 ? "warning" : "warnings"}`,
    others && `${others} ${others === 1 ? "note" : "notes"}`,
  ].filter(Boolean);
  if (parts.length === 0) return "no problems";
  return parts.length === 1 ? String(parts[0]) : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
}

export interface SaveResult {
  saved: boolean;
  diagnostics: Diagnostic[];
}

export interface CheckResult {
  diagnostics: Diagnostic[];
}

export interface Formatted {
  source: string;
}

/** Recurring verb schedule: either fixed interval (`every` seconds) or a `cron` expression. */
export interface Schedule {
  every: number | null;
  cron: string | null;
  enabled: boolean;
  next_run: When | null;
}

export type ScheduleChange = { every: number } | { cron: string };

/** Admin player listing entry with object/schedule counts and quota overrides (`null` = world default). */
export interface AdminPlayer {
  id: ObjId;
  name: string;
  login: string;
  created_at: When | null;
  last_seen: When | null;
  objects: number;
  quota: PlayerQuota;
  /** Active schedule count (omitted by older servers). */
  schedules?: number;
  /** Optional server hint marking wizard accounts exempt from quotas. */
  wizard?: boolean;
  grants?: string[];
  identity?: Identity | null;
  /** Account disabled flag and optional reason (`""` if no reason, `null` when enabled). */
  disabled?: boolean;
  disabled_reason?: string | null;
  status?: PlayerStatus;
  /** Previous display names ordered newest first. */
  former_names?: FormerName[];
}

export interface FormerName {
  name: string;
  until: When;
}

/** Live quota usage for a connected player (`GET /api/admin/usage`). */
export interface PlayerUsage {
  id: ObjId;
  name: string;
  status?: PlayerStatus;
  quota: Quota;
}

/** Per-player quota overrides (`null` inherits the world default). */
export interface PlayerQuota {
  objects: number | null;
  schedules?: number | null;
}
export type QuotaKind = "objects" | "schedules";

/** Player presence state (`idle` after 10 minutes quiet; `away` during grace period or `@away`). */
export type PlayerStatus = "online" | "idle" | "away" | "offline";
export const PLAYER_STATUSES: readonly PlayerStatus[] = ["online", "idle", "away", "offline"];

export function playerStatus(value: unknown): PlayerStatus | undefined {
  return PLAYER_STATUSES.find((status) => status === value);
}

/** Maximum character length for a disable-account reason. */
export const MAX_REASON = 200;

/** What happens to a deleted player's objects: recycle them (`delete`) or transfer to a former-player toad (`keep`). */
export type ObjectsFate = "delete" | "keep";

/** Summary returned when an admin deletes a player account. */
export interface PlayerDeleted {
  recycled: number;
  kept: number;
  returned: number;
  toad: Ref | null;
}

export type ReportId = number | string;

/** Player moderation report shown in the Admin pane. */
export interface Report {
  id: ReportId;
  reporter: (Ref & { login?: string }) | null;
  /** Reporter comment (may be empty for direct-message reports). */
  text: string;
  where: Ref | ObjId | string | null;
  created_at: When;
  resolved: boolean;
  resolved_at?: When | null;
  /** Snapshot of the reported direct message, if any (the only way admins inspect private messages). */
  message?: ReportedMessage | null;
  resolved_by?: Ref | null;
  note?: string;
}

/** Maximum character length for an admin report-resolution note. */
export const MAX_NOTE = 500;

/** Immutable snapshot of a reported direct message stored on a `Report`. */
export interface ReportedMessage {
  sender: Ref;
  sent_at: When;
  text: string;
}

/** Normalizes raw `/api/admin/reports` entries, validating `message`, `resolved_by`, and `note`. */
export function reportsOf(value: unknown): Report[] {
  return list(value).flatMap((r): Report[] => {
    if (!isRecord(r)) return [];
    const report = r as unknown as Report;
    const checked = {
      ...("message" in r ? { message: reportedMessage(r.message) } : {}),
      ...("resolved_by" in r ? { resolved_by: toRef(r.resolved_by) } : {}),
      ...("note" in r ? { note: typeof r.note === "string" ? r.note : "" } : {}),
    };
    return [{ ...report, ...checked }];
  });
}

export function reportedMessage(value: unknown): ReportedMessage | null {
  if (!isRecord(value)) return null;
  const sender = toRef(value.sender);
  const sentAt = value.sent_at;
  if (!sender || typeof value.text !== "string" || !(typeof sentAt === "number" || typeof sentAt === "string")) {
    return null;
  }
  return { sender, sent_at: sentAt, text: value.text };
}

/** World configuration exposed to admins and wizards via `GET /api/admin/settings`. */
export interface AdminSettings {
  default_quota: number;
  signup: boolean;
  default_grants?: string[];
  public_url?: string | null;
  world_name?: string;
  /** Markdown terms text (`""` disables terms) and minimum sign-up age (`0` disables age check). */
  terms?: string;
  min_age?: number;
  /** Message of the day shown on connect (`""` disables it). */
  motd?: string;
  default_schedules?: number;
  password_min_length?: number;
  password_classes?: number;
  /** Wizard-only lock preventing edits to core objects. */
  core_locked?: boolean;
  /** Recent core-lock audit log, newest first (up to 20 entries). */
  core_changes?: CoreChange[];
  /** Wizard-only default parent (`null` = generic player) and starter features for new players. */
  new_player_prototype?: NewPlayerChoice | null;
  new_player_features?: NewPlayerChoice[];
}

export interface CoreChange {
  locked: boolean;
  by: Ref | null;
  at: When;
}

export function coreChangesOf(value: unknown): CoreChange[] {
  return list(value).flatMap((c): CoreChange[] => {
    if (!isRecord(c) || typeof c.locked !== "boolean") return [];
    const at = c.at;
    if (!(typeof at === "number" || typeof at === "string")) return [];
    return [{ locked: c.locked, by: toRef(c.by), at }];
  });
}

/** Configured new-player prototype or starter feature (`name: null` if recycled; `problem` if invalid). */
export interface NewPlayerChoice {
  id: ObjId;
  name: string | null;
  problem: string | null;
}

/** Partial update payload for `PUT /api/admin/settings` (prototype/features are passed as object IDs). */
export type AdminSettingsChange = Partial<Omit<AdminSettings, "new_player_prototype" | "new_player_features">> & {
  new_player_prototype?: ObjId | null;
  new_player_features?: ObjId[];
};

export interface Passkey {
  id: PasskeyId;
  name: string;
  created_at: When;
  last_used: When | null;
  transports?: string[] | null;
}
export type PasskeyId = number | string;

/** WebAuthn credential serialized with base64url binary fields by `passkeys.ts`. */
export interface PasskeyCredential {
  id: string;
  rawId: string;
  type: string;
  response: Record<string, string | string[]>;
  clientExtensionResults: Record<string, unknown>;
}

export type InviteId = number | string;

/** Sign-up invite returned by `/api/admin/invites` (ordered newest first). */
export interface Invite {
  id: InviteId;
  code: string;
  /** Relative invite URL (`/?invite=CODE`). */
  path: string;
  /** Absolute invite URL when `public_url` is configured, otherwise null. */
  url: string | null;
  /** Remaining uses, or null for unlimited. */
  uses_left: number | null;
  /** Expiration timestamp, or null if it never expires. */
  expires_at: When | null;
  note: string | null;
  created_by: Ref;
  created_at?: When;
  /** Logins created using this invite, in chronological order. */
  used_by: string[];
  valid?: boolean;
}

export interface NewInvite {
  uses: number | null;
  expires_in_days: number | null;
  note: string;
}

export type InviteProbe = { valid: true; world: string; note?: string | null } | { valid: false };

/** Source scope of a console command matched for the current player and room. */
export type CommandScope = "player" | "held" | "set" | "feature" | "room" | "exit" | "sys";

/** Parameter kind for a command pattern slot, inferred from the verb's type annotations. */
export type SlotKind =
  | "thing"
  | "things"
  | "thing or words"
  | "person"
  | "player"
  | "text"
  | "number"
  | "expression";

export interface OfferedCommand {
  pattern: string;
  object: Ref;
  scope: CommandScope;
  /** First line of the verb docstring, or `""` if undocumented or unreadable. */
  description: string;
  /** Slot kinds by placeholder name (excluding `<this>`). */
  slots?: Record<string, SlotKind>;
}

/**
 * Location category of an object in command completion:
 * `inside` means inside a visible container (`note in desk`); `carried` means held by another player (`Bob's hat`).
 */
export type ThingWhere = "held" | "here" | "exit" | "player" | "inside" | "carried";
const THING_WHERE: readonly string[] = ["held", "here", "exit", "player", "inside", "carried"];

/** Object eligible for command-line completion (`in` references its container or holder; `orders` accepts directed speech). */
export interface ThingInReach {
  id: ObjId;
  name: string;
  aliases: string[];
  where: ThingWhere;
  in?: ObjId;
  orders?: boolean;
}

export const PRONOUN_POSSESSIVES = ["his", "her", "their"] as const;
export type PronounPossessive = (typeof PRONOUN_POSSESSIVES)[number];

/** Maps possessive pronouns (`his`/`her`/`their`) to the matching player currently in reach. */
export type Possessives = Partial<Record<PronounPossessive, ObjId>>;

/** Payload from `GET /api/commands` driving console completion, hints, and `;` eval completion. */
export interface CommandList {
  commands: OfferedCommand[];
  builtins: Builtin[];
  things: ThingInReach[];
  possessives: Possessives;
  players: ThingInReach[];
}

/** Sandbox builtin metadata (`BUILTIN_STUBS`) used by editor and eval-line completion. */
export interface Builtin {
  name: string;
  signature: string;
  doc: string;
}

/** Validates builtins from `/api/commands` (also accepts bare string names from older servers). */
export function builtinsOf(value: unknown): Builtin[] {
  const text = (field: unknown) => (typeof field === "string" ? field : "");
  return list(value).flatMap((b): Builtin[] => {
    if (typeof b === "string") return b ? [{ name: b, signature: "", doc: "" }] : [];
    if (!isRecord(b) || typeof b.name !== "string" || !b.name) return [];
    return [{ name: b.name, signature: text(b.signature), doc: text(b.doc) }];
  });
}

export function playersOf(value: unknown): ThingInReach[] {
  return list(value).flatMap((p): ThingInReach[] => {
    if (!isRecord(p)) return [];
    const id = objectId(p.id);
    if (id === null || typeof p.name !== "string" || !p.name.trim()) return [];
    return [{ id, name: p.name, aliases: [], where: "player" }];
  });
}

export function possessivesOf(value: unknown): Possessives {
  const out: Possessives = {};
  if (!isRecord(value)) return out;
  for (const word of PRONOUN_POSSESSIVES) {
    const id = objectId(value[word]);
    if (id !== null) out[word] = id;
  }
  return out;
}

export function thingsInReach(value: unknown): ThingInReach[] {
  return list(value).flatMap((t): ThingInReach[] => {
    if (!isRecord(t)) return [];
    const id = objectId(t.id);
    if (id === null || typeof t.name !== "string" || !t.name.trim()) return [];
    const aliases = list(t.aliases).filter((a): a is string => typeof a === "string" && a.trim() !== "");
    const where = THING_WHERE.includes(t.where as string) ? (t.where as ThingWhere) : "here";
    const orders = t.orders === true ? { orders: true } : {};
    if (where !== "inside" && where !== "carried") return [{ id, name: t.name, aliases, where, ...orders }];
    // Drop `inside`/`carried` items without a valid container/holder ID since they cannot be referenced.
    const holder = objectId(t.in);
    return holder === null ? [] : [{ id, name: t.name, aliases, where, in: holder }];
  });
}

/** Returns true if the player has permission to evaluate Python via `;` (programmer or wizard). */
export function programs(me: Pick<Me, "wizard" | "grants">): boolean {
  return me.wizard === true || (me.grants ?? []).some((g) => g === "programmer" || g === "wizard");
}

