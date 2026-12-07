// MockAccounts: administration, moderation reports, direct messages, consent, invites, passkeys, and OIDC.

import {
  MAX_MESSAGE,
  type AdminPlayer,
  type AdminSettings,
  type AuthInfo,
  type Consent,
  type Identity,
  type Invite,
  type InviteProbe,
  type Me,
  type NamePart,
  type ObjId,
  type Passkey,
  type PendingSignup,
  type PlayerDeleted,
  type PlayerUsage,
  type Quota,
  type Report,
} from "../moot";
import { MockBase } from "./base";
import {
  acceptFirst,
  ACCOUNT_DISABLED,
  CONFIRM_LOGIN,
  FLOW_MS,
  GIVE_CURRENT,
  GRANT_NAMES,
  inboxFull,
  INVITE_EXPIRED,
  INVITE_SPENT,
  INVITE_UNKNOWN,
  LAST_WAY_IN,
  LOGGED_IN,
  lookAlikeRefusal,
  MAX_AGE,
  MAX_PASSKEYS,
  MAX_REASON,
  messageTooLong,
  mockBase64url,
  mockBytes,
  mockRuleText,
  NAME_TAKEN,
  NO_CEREMONY,
  NO_SIGNUP_CEREMONY,
  noPassword,
  noSuchMessage,
  NOT_REGISTERED,
  NOT_TO_YOURSELF,
  NOT_YOURSELF,
  notAPlayer,
  noteTooLong,
  oidcOnlySignup,
  OLD_PASSWORD_REFUSAL,
  ONLY_WIZARDS_GRANT,
  ONLY_WIZARDS_NEW_PLAYERS,
  PASSKEY_NAME_RULE,
  PASSKEY_NOT_THEIRS,
  PASSKEY_UNKNOWN,
  passkeyName,
  passwordClasses,
  REGISTER_EXPIRED,
  REGISTERED_ALREADY,
  REMOVE_LAST,
  REPORT_AGAIN_SOON,
  reportOwnMessage,
  SET_PASSWORD_FIRST,
  signInFirst,
  SIGNUP_CLOSED,
  TOO_MANY_ACCOUNTS,
  TOO_MANY_PASSKEYS,
  tooManyMessages,
  WRITE_SOMETHING,
  WRONG_CURRENT,
  type MockPasskey,
} from "./messages";
import { guidePage } from "./guides";
import { FIRST_ROOM, PLAYER, THING } from "./seed";
import {
  DAY,
  told,
  type Account,
  type Landing,
  type MockInvite,
  type MockMessage,
  type MockObject,
  type MockReport,
  type Reply,
} from "./types";

export class MockAccounts extends MockBase {
  /** Return whether the world has terms that `account` has not yet accepted. */
  termsChanged(account: Account): boolean {
    return this.terms !== "" && account.accepted?.hash !== this.termsHash();
  }

  /** Return whether commands (other than `@quit`, `@abort`, and `help`) are blocked until `account` accepts terms. */
  protected gated(account: Account): boolean {
    return this.termsGate && this.termsChanged(account);
  }

  // -- Administration -----------------------------------------------------------

  protected administers(player: ObjId): boolean {
    return this.grantsOf(player).some((g) => g === "wizard" || g === "admin");
  }

  protected players(): AdminPlayer[] {
    return this.accounts
      .map((a) => ({
        id: a.player,
        name: this.obj(a.player).name,
        login: a.login,
        created_at: a.created_at,
        last_seen: a.last_seen,
        objects: this.owned(a.player).length,
        quota: {
          objects: this.quotas.get(a.player) ?? null,
          ...(this.scheduleLimit === null ? {} : { schedules: this.scheduleQuotas.get(a.player) ?? null }),
        },
        ...(this.scheduleLimit === null ? {} : { schedules: this.schedulesOf(a.player) }),
        grants: this.grantsOf(a.player),
        identity: this.identityOf(a),
        disabled: a.disabled === true,
        disabled_reason: a.disabled ? (a.disabled_reason ?? "") : null,
        status: this.statusOf(a.player),
        former_names: (this.formerNames.get(a.player) ?? []).map((f) => ({ name: f.name, until: f.until / 1000 })),
      }))
      .sort((x, y) => x.id - y.id);
  }

  /** Return whether `player` holds a `wizard` or `admin` grant (requiring a wizard to moderate). */
  protected lofty(player: ObjId): boolean {
    return this.grantsOf(player).some((g) => g === "wizard" || g === "admin");
  }

  /** Return whether `viewer` can inspect or kill `owner`'s tasks (own tasks, any for wizards, non-staff for admins). */
  protected oversees(viewer: ObjId, owner: ObjId): boolean {
    if (viewer === owner || this.obj(viewer).wizard) return true;
    return this.grantsOf(viewer).includes("admin") && !(this.objects.has(owner) && this.lofty(owner));
  }

  /** Return quota usage for all non-offline players, ordered by object ID. */
  protected usage(): PlayerUsage[] {
    return this.accounts
      .map((a) => a.player)
      .filter((id) => this.statusOf(id) !== "offline")
      .sort((x, y) => x - y)
      .map((id) => {
        const quota: Quota = this.quotaOf(id);
        if (this.scheduleLimit !== null) {
          const own = this.scheduleQuotas.get(id) ?? this.scheduleLimit;
          quota.schedules = { used: this.schedulesOf(id), limit: this.obj(id).wizard ? null : own };
        }
        return { id, name: this.obj(id).name, status: this.statusOf(id), quota };
      });
  }

  /** Build the refusal message when a non-wizard tries to moderate a wizard or admin. */
  protected onlyWizards(player: ObjId, action: string): string {
    const what = this.grantsOf(player).includes("wizard") ? "a wizard" : "an admin";
    return `${this.obj(player).name} is ${what}. Only a wizard can ${action} them.`;
  }

  protected isLastWizard(player: ObjId): boolean {
    const wizards = this.accounts.filter((a) => this.obj(a.player).wizard);
    return wizards.length === 1 && wizards[0].player === player;
  }

  protected boot(id: ObjId): Reply {
    if (!this.accounts.some((a) => a.player === id)) return [404, { error: `#${id} is not a player with an account` }];
    this.closeSessions(id, 4002, "An admin disconnected you.");
    return [204];
  }

  /**
   * Delete an account matching server `delete_player`: either recycle the player and owned objects (`"delete"`),
   * or turn the player into a toad keeping owned objects (`"keep"`). Carried objects owned by others return to
   * The First Room.
   */
  protected removeAccount(account: Account, objects: "delete" | "keep"): PlayerDeleted {
    const id = account.player;
    this.endSessions(id, "Your account is deleted.");
    this.accounts.splice(this.accounts.indexOf(account), 1);
    const owned = this.owned(id);
    const others = this.contents(id).filter((o) => o.owner !== id);
    for (const o of others) o.location = FIRST_ROOM;
    this.quotas.delete(id);
    this.grants.delete(id);
    this.tasks = this.tasks.filter((t) => t.owner !== id);
    if (objects === "delete") {
      for (const o of owned) this.objects.delete(o.id);
      this.objects.delete(id);
      return { recycled: owned.length + 1, kept: 0, returned: others.length, toad: null };
    }
    const toad = this.obj(id);
    toad.name = `${toad.name} (former player)`;
    toad.parent = THING;
    return { recycled: 0, kept: owned.length, returned: others.length, toad: { id, name: toad.name } };
  }

  protected deleteOwnAccount(b: Record<string, unknown>): Reply {
    const account = this.session!;
    if (b.confirm !== account.login) return [400, { error: CONFIRM_LOGIN }];
    if (b.objects !== "delete" && b.objects !== "keep")
      return [400, { error: 'Choose what happens to what you own: "delete" or "keep".' }];
    if (account.password !== null) {
      if (typeof b.password !== "string") return [400, { error: "Enter your password too." }];
      if (b.password !== account.password) return [403, { error: "That password is wrong." }];
    }
    if (this.isLastWizard(account.player))
      return [403, { error: `${this.obj(account.player).name} is the last wizard and can't be deleted. Make another wizard first.` }];
    this.removeAccount(account, b.objects);
    return [204];
  }

  protected deletePlayer(viewer: ObjId, id: ObjId, b: Record<string, unknown>): Reply {
    const account = this.accounts.find((a) => a.player === id);
    if (!account) return [404, { error: `#${id} is not a player with an account` }];
    if (b.objects !== "delete" && b.objects !== "keep")
      return [400, { error: 'Send {"objects": "delete" or "keep"}.' }];
    if (id === viewer) return [409, { error: NOT_YOURSELF }];
    if (this.lofty(id) && !this.obj(viewer).wizard) return [403, { error: this.onlyWizards(id, "delete") }];
    if (this.isLastWizard(id)) {
      const name = this.obj(id).name;
      return [409, { error: `${name} is the last wizard and can't be deleted. Make another wizard first.` }];
    }
    return [200, this.removeAccount(account, b.objects)];
  }

  /** Build the account data export payload (account metadata, player object, and owned objects). */
  protected exportOf(account: Account): Record<string, unknown> {
    const player = this.obj(account.player);
    const view = (o: MockObject) => ({ id: o.id, name: o.name, parent: o.parent, location: o.location });
    return {
      account: { login: account.login, created_at: account.created_at, identity: this.identityOf(account) },
      player: view(player),
      objects: this.owned(account.player).map(view),
    };
  }

  // -- Reports ------------------------------------------------------------------

  /** Record a player report (matching `@report`) and notify connected admins. */
  report(reporter: ObjId, text: string, where: ObjId | null = FIRST_ROOM, resolved = false): MockReport {
    const report: MockReport = { id: this.nextReport++, reporter, text, where, created: this.clock, resolved };
    if (resolved) report.resolvedAt = this.clock;
    this.clock += 60_000;
    this.reports.push(report);
    this.reportsChanged();
    return report;
  }

  /** Emit a `reports` count event if the session player is a wizard or admin. */
  protected reportsChanged(): void {
    const player = this.session?.player;
    if (player === undefined || !this.administers(player)) return;
    this.tell({ type: "reports", open: this.reports.filter((r) => !r.resolved).length });
  }

  /** Serialize a report for the admin API (timestamps in epoch seconds; `reporter` is `null` if deleted). */
  reportView(r: MockReport): Report {
    const account = this.accounts.find((a) => a.player === r.reporter);
    const seconds = (ms: number) => Math.floor(ms / 1000);
    return {
      id: r.id,
      reporter: account ? { id: r.reporter, name: this.obj(r.reporter).name, login: account.login } : null,
      text: r.text,
      where: r.where === null ? "" : (this.objects.get(r.where)?.name ?? ""),
      created_at: seconds(r.created),
      resolved: r.resolved,
      resolved_at: r.resolved ? seconds(r.resolvedAt ?? r.created) : null,
      message: r.message
        ? {
            sender: { id: r.message.sender, name: r.message.name },
            sent_at: seconds(r.message.sent),
            text: r.message.text,
          }
        : null,
      resolved_by: r.resolved && r.resolvedBy !== undefined ? this.ref(r.resolvedBy) : null,
      note: r.note ?? "",
    };
  }

  /** Mark report `id` resolved by `by` with an optional admin `note`. */
  resolve(id: number, by: ObjId, note = ""): void {
    const report = this.reports.find((r) => r.id === id);
    if (!report) throw new Error(`no report ${id}`);
    Object.assign(report, { resolved: true, resolvedAt: this.clock, resolvedBy: by, note });
    this.reportsChanged();
  }

  protected resolveReport(id: number, viewer: ObjId, b: Record<string, unknown>): Reply {
    if (!this.reports.some((r) => r.id === id)) return [404, { error: `There is no report ${id}.` }];
    if (b.note !== undefined && typeof b.note !== "string") return [400, { error: "A note is text." }];
    // Normalize whitespace to a single line and enforce the 500-character limit.
    const note = String(b.note ?? "")
      .split(/\s+/)
      .filter(Boolean)
      .join(" ");
    if ([...note].length > 500) return [400, { error: noteTooLong([...note].length) }];
    this.resolve(id, viewer, note);
    return [204];
  }

  protected deleteReport(id: number): Reply {
    if (!this.reports.some((r) => r.id === id)) return [404, { error: `There is no report ${id}.` }];
    this.reports = this.reports.filter((r) => r.id !== id);
    this.reportsChanged();
    return [204];
  }

  // -- Messages -----------------------------------------------------------------
  // Each message is stored twice (sender and recipient inbox copies), numbered independently per inbox.
  // Incoming messages emit a `via`-tagged text event and an `inbox` unread count update to the session player.

  /** Return whether `id` is an active player object with an account. */
  protected isPlayerId(id: ObjId): boolean {
    return this.accounts.some((a) => a.player === id) && this.objects.has(id);
  }

  /** Count unread incoming messages in `player`'s inbox. */
  unreadOf(player: ObjId): number {
    return this.messages.filter((m) => m.owner === player && m.recipient === player && !m.read).length;
  }

  /** Emit an `inbox` unread count event if `player` is the active session player. */
  protected inboxChanged(player: ObjId): void {
    if (this.session?.player === player) this.tell({ type: "inbox", unread: this.unreadOf(player) });
  }

  /** Serialize a conversation counterpart for the inbox API (`#id` if deleted). */
  protected party(id: ObjId): { id: ObjId; name: string; player: boolean } {
    const o = this.objects.get(id);
    return { id, name: o ? o.name : `#${id}`, player: this.isPlayerId(id) };
  }

  /** Serialize an inbox message for the HTTP API. */
  protected messageView(m: MockMessage) {
    const mine = m.sender === m.owner;
    return { number: m.number, mine, sent_at: m.sent / 1000, text: m.text, new: !mine && !m.read };
  }

  /** Return all messages in `owner`'s inbox exchanged with `other`, oldest first. */
  protected conversationOf(owner: ObjId, other: ObjId): MockMessage[] {
    return this.messages
      .filter((m) => m.owner === owner && (m.sender === other || m.recipient === other) && m.sender !== m.recipient)
      .sort((a, b) => a.number - b.number);
  }

  /** Append a message to `owner`'s inbox with the next monotonic message number. */
  protected keep(owner: ObjId, message: Omit<MockMessage, "owner" | "number">): MockMessage {
    const number = (this.inboxNumbers.get(owner) ?? 0) + 1;
    this.inboxNumbers.set(owner, number);
    const kept = { ...message, owner, number };
    this.messages.push(kept);
    return kept;
  }

  /**
   * Send a message from `sender` to `recipient` (matching server `send`), enforcing length, rate, and inbox limits.
   * Returns the sender's copy or `[status, error]`; notifies the recipient immediately if they are the session player.
   */
  sendMessage(sender: ObjId, recipient: ObjId, words: unknown, at = Date.now()): MockMessage | [number, string] {
    if (!this.isPlayerId(recipient)) return [404, notAPlayer(recipient)];
    if (recipient === sender) return [400, NOT_TO_YOURSELF];
    if (typeof words !== "string") return [400, "A message is text."];
    const text = words.split(/\r\n|\r|\n/).join("\n").trim();
    const length = [...text].length;
    if (!text) return [400, WRITE_SOMETHING];
    if (length > MAX_MESSAGE) return [400, messageTooLong(MAX_MESSAGE, length)];
    const sent = (this.sends.get(sender) ?? []).filter((t) => t > at - 3_600_000);
    if (sent.length >= this.messagesPerHour) return [429, tooManyMessages(this.messagesPerHour)];
    const size = (owner: ObjId) => this.messages.filter((m) => m.owner === owner).length;
    if (size(recipient) >= this.maxInbox) return [429, inboxFull(this.obj(recipient).name)];
    this.sends.set(sender, [...sent, at]);
    const mine = this.keep(sender, { sender, recipient, text, sent: at, read: true });
    this.keep(recipient, { sender, recipient, text, sent: at, read: false });
    if (this.session?.player === recipient) {
      const from = this.obj(sender);
      const line = text.split("\n").join(" ");
      const via = [{ id: sender, name: from.name }];
      this.tell({ type: "text", via, ...told(this.namePart(from), ` sends you a message: ${line}`) });
      this.inboxChanged(recipient);
    }
    return mine;
  }

  /**
   * Build the confirmation text events shown to the sender (matching server `send_and_tell`), including an offline
   * notice when the recipient is not connected.
   */
  sentLines(to: ObjId, words: string, run: number): object[] {
    const part = this.namePart(this.obj(to));
    const line = words.split(/\s+/).filter(Boolean).join(" ");
    const lines = [{ type: "text", run, ...told("You send ", part, ` a message: ${line}`) }];
    if (this.statusOf(to) === "offline") {
      const waits = " is not connected. Your message waits in their inbox.";
      lines.push({ type: "text", run, ...told(part, waits) });
    }
    return lines;
  }

  /** Resolve a player reference (`#id`, `me`, or case-insensitive full name). */
  protected playerNamed(viewer: ObjId, words: string): ObjId | null {
    const said = words.trim().toLowerCase().split(/\s+/).join(" ");
    if (said === "me") return viewer;
    const numbered = said.match(/^#(\d+)$/);
    if (numbered) return Number(numbered[1]);
    const named = (id: ObjId) => this.objects.get(id)?.name.toLowerCase().split(/\s+/).join(" ");
    return this.accounts.find((a) => named(a.player) === said)?.player ?? null;
  }

  /** Build a rich-text `NamePart` for a conversation counterpart (with status if active, or `thing` if deleted). */
  protected partyPart(id: ObjId): NamePart {
    const o = this.objects.get(id);
    if (this.isPlayerId(id)) return { id, name: o!.name, kind: "player", status: this.statusOf(id) };
    return { id, name: o ? o.name : `#${id}`, kind: "thing" };
  }

  /** Collapse a message to one line truncated to 80 characters for `@inbox` previews. */
  protected static latestLine(text: string): string {
    const line = text.split(/\s+/).filter(Boolean).join(" ");
    return line.length <= 80 ? line : `${line.slice(0, 77)}...`;
  }

  /** Format an inbox message for a console card and mark it as read. */
  protected letter(viewer: ObjId, m: MockMessage, other?: ObjId) {
    const fresh = m.recipient === viewer && !m.read;
    m.read = true;
    const from = m.sender === viewer ? "me" : "them";
    const shown = { number: m.number, from, sent_at: m.sent / 1000, text: m.text, new: fresh };
    return other === undefined ? shown : { ...shown, other: this.partyPart(other) };
  }

  /** Deliver a message from `sender` to the active session player (test helper). */
  messageFrom(sender: ObjId, words: string, at = Date.now()): MockMessage {
    const to = this.session?.player;
    if (to === undefined) throw new Error("no one is logged in");
    const sent = this.sendMessage(sender, to, words, at);
    if (Array.isArray(sent)) throw new Error(sent[1]);
    return sent;
  }

  /** Build `GET /api/inbox`: conversation summaries ordered by newest message first. */
  protected inboxView(viewer: ObjId) {
    const others = new Map<ObjId, MockMessage[]>();
    for (const m of this.messages.filter((m) => m.owner === viewer).sort((a, b) => a.number - b.number)) {
      const other = m.sender === viewer ? m.recipient : m.sender;
      others.set(other, [...(others.get(other) ?? []), m]);
    }
    const conversations = [...others].map(([other, held]) => ({
      with: this.party(other),
      count: held.length,
      unread: held.filter((m) => m.recipient === viewer && !m.read).length,
      latest: this.messageView(held[held.length - 1]),
    }));
    conversations.sort((a, b) => b.latest.number - a.latest.number);
    return { unread: this.unreadOf(viewer), conversations };
  }

  /** Handle `GET /api/inbox/{id}`: return up to `limit` messages with `other`, optionally before `before`. */
  protected conversationView(viewer: ObjId, other: ObjId, url: URL): Reply {
    const before = url.searchParams.get("before");
    const limit = url.searchParams.get("limit");
    if ((before !== null && !/^\d+$/.test(before)) || (limit !== null && !/^\d+$/.test(limit))) {
      return [400, { error: "Give before and limit as whole numbers." }];
    }
    if (!this.objects.has(other) && this.conversationOf(viewer, other).length === 0 && !this.isPlayerId(other)) {
      return [200, { with: this.party(other), messages: [], more: false }];
    }
    const most = Math.max(1, Math.min(limit === null ? 50 : Number(limit), 100));
    const held = this.conversationOf(viewer, other).filter((m) => before === null || m.number < Number(before));
    const shown = held.slice(-most);
    const messages = shown.map((m) => this.messageView(m));
    return [200, { with: this.party(other), messages, more: held.length > most }];
  }

  /** Handle `POST /api/inbox/{id}/read`: mark messages from `other` read (all, or up through `through`). */
  protected markRead(viewer: ObjId, other: ObjId, b: Record<string, unknown>): Reply {
    const through = b.through;
    if (through !== undefined && (typeof through !== "number" || !Number.isInteger(through))) {
      return [400, { error: 'Mark messages read with {}, or {"through": number}.' }];
    }
    let changed = false;
    for (const m of this.conversationOf(viewer, other)) {
      if (m.recipient !== viewer || m.read || (through !== undefined && m.number > through)) continue;
      m.read = true;
      changed = true;
    }
    if (changed) this.inboxChanged(viewer);
    return [200, { unread: this.unreadOf(viewer) }];
  }

  /** Handle `DELETE /api/inbox/{id}` (or a single message number) in the viewer's inbox only. */
  protected deleteMessages(viewer: ObjId, other: ObjId, number?: number): Reply {
    const held = this.conversationOf(viewer, other);
    const going = number === undefined ? held : held.filter((m) => m.number === number);
    if (number !== undefined && going.length === 0) return [404, { error: noSuchMessage(number) }];
    const unread = this.unreadOf(viewer);
    this.messages = this.messages.filter((m) => !going.includes(m));
    if (this.unreadOf(viewer) !== unread) this.inboxChanged(viewer);
    return [204];
  }

  /** Handle `POST /api/inbox/{id}/{number}/report`: file a report with a snapshot of the message. */
  reportMessage(viewer: ObjId, other: ObjId, number: number, b: Record<string, unknown>): Reply {
    const found = this.conversationOf(viewer, other).find((m) => m.number === number);
    if (!found) return [404, { error: noSuchMessage(number) }];
    if (found.sender === viewer) return [400, { error: reportOwnMessage(number) }];
    const why = b.text === undefined ? "" : b.text;
    if (typeof why !== "string") return [400, { error: 'Report a message with {}, or {"text": why}.' }];
    const last = this.reportedAt.get(viewer);
    if (last !== undefined && Date.now() - last < 60_000) return [429, { error: REPORT_AGAIN_SOON }];
    this.reportedAt.set(viewer, Date.now());
    const report = this.report(viewer, why.trim(), this.obj(viewer).location);
    report.message = { sender: found.sender, name: this.party(found.sender).name, sent: found.sent, text: found.text };
    return [201, { report: report.id }];
  }

  /**
   * Check whether `login` matches or visually mimics an existing player name (case-insensitive, stripped of
   * punctuation/spaces, and confusable-folded for `I`/`1`/`l`, `O`/`0`/`o`, `rn`/`m`, `vv`/`w`). Returns a refusal
   * message or `null`.
   */
  nameClash(login: string): string | null {
    const folded = (name: string) => [...name].filter((c) => !" -'._".includes(c)).join("");
    const shape = (name: string) => {
      const looks: Record<string, string> = { I: "l", "1": "l", O: "o", "0": "o" };
      const out = [...folded(name)].map((c) => looks[c] ?? (c === "L" ? c : c.toLowerCase())).join("");
      return out.replace(/rn/g, "m").replace(/vv/g, "w");
    };
    const names = this.accounts.filter((a) => this.objects.has(a.player)).map((a) => this.obj(a.player).name);
    if (names.some((n) => n.toLowerCase() === login.toLowerCase())) return NAME_TAKEN;
    const alike = (n: string) => folded(n).toLowerCase() === folded(login).toLowerCase() || shape(n) === shape(login);
    const like = names.find(alike);
    return like === undefined ? null : lookAlikeRefusal(like);
  }

  // -- Consent ------------------------------------------------------------------

  /** Return sign-up consent requirements for `/api/auth`, or `null` if none are configured. */
  consent(): Consent | null {
    return this.minAge > 0 || this.terms ? { min_age: this.minAge, terms: this.terms !== "" } : null;
  }

  /** Compute a version hash of the current terms text to track acceptance. */
  termsHash(): string {
    let hash = 5381;
    for (const c of this.terms) hash = ((hash * 33) ^ c.charCodeAt(0)) >>> 0;
    return hash.toString(16);
  }

  /** Record that `account` accepted the current terms version. */
  acceptTerms(account: Account): void {
    account.accepted = { at: this.clock, hash: this.termsHash() };
  }

  /** Render `/terms` as an HTML page (escaped preformatted text in the mock). */
  protected termsPage(): Reply {
    if (!this.terms) return [404, guidePage("No terms", "<h1>This world has no terms</h1>\n")];
    const escaped = this.terms.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    return [200, guidePage("Terms", `<pre>${escaped}</pre>\n`)];
  }

  /** Validate a grant list; only wizards may add or remove `wizard` or `admin`. */
  protected checkGrants(viewer: ObjId, grants: unknown, before: string[]): { grants: string[] } | { refused: Reply } {
    if (!Array.isArray(grants) || !grants.every((g) => typeof g === "string" && GRANT_NAMES.includes(g)))
      return { refused: [400, { error: `Grants are a list of ${GRANT_NAMES.join(", ")}.` }] };
    const lofty = (g: string) => g === "wizard" || g === "admin";
    const changed = GRANT_NAMES.filter((g) => lofty(g) && grants.includes(g) !== before.includes(g));
    if (changed.length > 0 && !this.obj(viewer).wizard) return { refused: [403, { error: ONLY_WIZARDS_GRANT }] };
    return { grants: grants as string[] };
  }

  protected setPlayer(viewer: ObjId, id: ObjId, b: Record<string, unknown>): Reply {
    const player = this.players().find((p) => p.id === id);
    if (!player) return [404, { error: `#${id} is not a player with an account` }];
    if (!("quota" in b) && !("grants" in b) && !("disabled" in b))
      return [400, { error: "Send a quota, grants, or whether they are disabled." }];
    if ("disabled_reason" in b) {
      if (b.disabled !== true) return [400, { error: "A 'disabled_reason' goes with 'disabled': true." }];
      if (typeof b.disabled_reason !== "string" || b.disabled_reason.length > MAX_REASON)
        return [400, { error: `Why an account is disabled is ${MAX_REASON} characters at most.` }];
    }
    if ("disabled" in b) {
      if (typeof b.disabled !== "boolean") return [400, { error: "'disabled' is true or false." }];
      if (b.disabled && id === viewer) return [409, { error: "You can't disable yourself." }];
      if (this.lofty(id) && !this.obj(viewer).wizard) return [403, { error: this.onlyWizards(id, "disable") }];
    }
    let grants: string[] | null = null;
    if ("grants" in b) {
      const checked = this.checkGrants(viewer, b.grants, player.grants ?? []);
      if ("refused" in checked) return checked.refused;
      grants = checked.grants;
      const wizards = this.accounts.filter((a) => this.obj(a.player).wizard);
      if (!grants.includes("wizard") && wizards.length === 1 && wizards[0].player === id)
        return [409, { error: `#${id} is the last wizard, and the world needs one` }];
    }
    if ("quota" in b) {
      // Update object quota, schedule quota (when enabled), or both.
      const quota = (b.quota ?? {}) as Record<string, unknown>;
      const kinds = this.scheduleLimit === null ? ["objects"] : ["objects", "schedules"];
      const given = kinds.filter((k) => k in quota);
      if (given.length === 0 || Object.keys(quota).some((k) => !kinds.includes(k)))
        return [400, { error: `A quota is of ${kinds.join(" or ")}.` }];
      for (const kind of given) {
        const limit = quota[kind];
        if (limit !== null && !(Number.isInteger(limit) && (limit as number) >= 0))
          return [400, { error: `A quota is a whole number of ${kind}, or null for the default.` }];
      }
      for (const kind of given) {
        const quotas = kind === "objects" ? this.quotas : this.scheduleQuotas;
        if (quota[kind] === null) quotas.delete(id);
        else quotas.set(id, quota[kind] as number);
      }
    }
    if (grants) this.grant(id, ...grants);
    if ("disabled" in b) {
      // Preserve an existing reason when re-disabling without a new one; clear reason on re-enable.
      const account = this.accounts.find((a) => a.player === id)!;
      const reason =
        typeof b.disabled_reason === "string" ? b.disabled_reason.split(/\s+/).filter(Boolean).join(" ") : null;
      account.disabled_reason = b.disabled ? (reason ?? (account.disabled ? account.disabled_reason : "") ?? "") : null;
      account.disabled = b.disabled as boolean;
      if (account.disabled) this.endSessions(id, "Your account is disabled.");
    }
    return [200, this.players().find((p) => p.id === id)];
  }

  protected settings(): AdminSettings {
    return {
      default_quota: this.objectLimit,
      signup: this.signupOpen,
      default_grants: [...this.defaultGrants],
      public_url: this.publicUrl,
      world_name: this.worldName,
      terms: this.terms,
      min_age: this.minAge,
      motd: this.motd,
      ...(this.scheduleLimit === null ? {} : { default_schedules: this.scheduleLimit }),
      ...(this.passwordRules === null
        ? {}
        : { password_min_length: this.passwordRules.min_length, password_classes: this.passwordRules.classes }),
      ...(this.coreLock === null
        ? {}
        : {
            core_locked: this.coreLock.locked,
            core_changes: [...this.coreChanges]
              .reverse()
              .slice(0, 20)
              .map((c) => ({ locked: c.locked, by: this.ref(c.by), at: c.at / 1000 })),
          }),
      new_player_prototype: this.newPlayerPrototype === null ? null : this.choice(this.newPlayerPrototype, "prototype"),
      new_player_features: this.newPlayerFeatures.map((f) => this.choice(f, "feature")),
    };
  }

  /** Serialize a configured new-player prototype or feature with its current validation problem, if any. */
  protected choice(id: ObjId, kind: "prototype" | "feature") {
    const problem = kind === "prototype" ? this.prototypeProblem(id) : this.featureProblem(id);
    return { id, name: this.objects.get(id)?.name ?? null, problem };
  }

  /** Validate `new_player_prototype` and `new_player_features` settings (wizard-only). */
  protected newPlayers(viewer: ObjId, b: Record<string, unknown>): { prototype?: ObjId | null; features?: ObjId[] } | Reply {
    if (!("new_player_prototype" in b) && !("new_player_features" in b)) return {};
    if (!this.obj(viewer).wizard) return [403, { error: ONLY_WIZARDS_NEW_PLAYERS }];
    const out: { prototype?: ObjId | null; features?: ObjId[] } = {};
    if ("new_player_prototype" in b) {
      const id = b.new_player_prototype;
      if (id !== null && !Number.isInteger(id))
        return [400, { error: "New players are made from an object. Give its number, or null for the generic player." }];
      const problem = id === null ? null : this.prototypeProblem(id as ObjId);
      if (problem) return [400, { error: problem }];
      out.prototype = id === PLAYER ? null : (id as ObjId | null);
    }
    if ("new_player_features" in b) {
      const ids = b.new_player_features;
      if (!Array.isArray(ids) || !ids.every((f) => Number.isInteger(f)))
        return [400, { error: "New players' features are a list of objects' numbers." }];
      const features = [...new Set(ids as ObjId[])];
      if (features.length > 20) return [400, { error: "A player has 20 features at most." }];
      const problem = features.map((f) => this.featureProblem(f)).find((p) => p !== null);
      if (problem) return [400, { error: problem }];
      out.features = features;
    }
    return out;
  }

  protected setSettings(viewer: ObjId, b: Record<string, unknown>): Reply {
    const known = [
      "default_quota",
      "signup",
      "default_grants",
      "public_url",
      "world_name",
      "terms",
      "min_age",
      "motd",
      ...(this.scheduleLimit === null ? [] : ["default_schedules"]),
      ...(this.passwordRules === null ? [] : ["password_min_length", "password_classes"]),
      ...(this.coreLock === null ? [] : ["core_locked"]),
      "new_player_prototype",
      "new_player_features",
    ];
    const whole = (key: string, min: number, max: number) =>
      !(key in b) || (Number.isInteger(b[key]) && (b[key] as number) >= min && (b[key] as number) <= max);
    // Range validation messages match server wording.
    if (!whole("default_schedules", 0, 1_000_000))
      return [400, { error: "A quota is a whole number of schedules, from 0 to 1000000." }];
    if (!whole("password_min_length", 8, 128))
      return [400, { error: "A password's minimum length is a whole number from 8 to 128." }];
    if (!whole("password_classes", 0, 4))
      return [
        400,
        {
          error:
            "A password's classes are a whole number from 0 to 4. It is how many of lowercase, uppercase, digits and symbols a password needs.",
        },
      ];
    if (Object.keys(b).length === 0 || Object.keys(b).some((k) => !known.includes(k)))
      return [400, { error: `Send the settings to change: any of ${known.join(", ")}.` }];
    if ("default_quota" in b && (!Number.isInteger(b.default_quota) || (b.default_quota as number) < 0))
      return [400, { error: "The default quota is a whole number of objects." }];
    if ("signup" in b && typeof b.signup !== "boolean") return [400, { error: "'signup' is true or false." }];
    if ("core_locked" in b && typeof b.core_locked !== "boolean")
      return [400, { error: "'core_locked' is true or false." }];
    if ("core_locked" in b && !this.obj(viewer).wizard)
      return [403, { error: "Only a wizard can lock or unlock the core." }];
    let grants: string[] | null = null;
    if ("default_grants" in b) {
      const checked = this.checkGrants(viewer, b.default_grants, this.defaultGrants);
      if ("refused" in checked) return checked.refused;
      if (checked.grants.includes("wizard")) return [400, { error: "Wizard can't be a default grant." }];
      grants = checked.grants;
    }
    const url = b.public_url;
    if ("public_url" in b && url !== null && !(typeof url === "string" && /^https?:\/\/[^\s/]+/.test(url)))
      return [400, { error: "The public address is a URL, such as https://moot.example.org, or null." }];
    const world = typeof b.world_name === "string" ? b.world_name.split(/\s+/).filter(Boolean).join(" ") : "";
    if ("world_name" in b && !(world && world.length <= 60))
      return [400, { error: "A world's name is 1 to 60 characters, with no control characters." }];
    if (
      "min_age" in b &&
      !(Number.isInteger(b.min_age) && (b.min_age as number) >= 0 && (b.min_age as number) <= MAX_AGE)
    )
      return [400, { error: `The minimum age is a whole number of years from 0 to ${MAX_AGE}. Use 0 for none.` }];
    if ("terms" in b && !(typeof b.terms === "string" && b.terms.length <= 100_000))
      return [400, { error: "The terms are markdown, of 100000 characters at most." }];
    if ("motd" in b && !(typeof b.motd === "string" && b.motd.length <= 4000))
      return [400, { error: "The message of the day is text, of 4000 characters at most, or '' for none." }];
    const newPlayers = this.newPlayers(viewer, b);
    if (Array.isArray(newPlayers)) return newPlayers;
    if (newPlayers.prototype !== undefined) this.newPlayerPrototype = newPlayers.prototype;
    if (newPlayers.features !== undefined) this.newPlayerFeatures = newPlayers.features;
    if ("motd" in b) this.motd = (b.motd as string).trim() ? (b.motd as string) : "";
    if ("min_age" in b) this.minAge = b.min_age as number;
    if ("terms" in b) this.terms = (b.terms as string).trim();
    if ("default_quota" in b) this.objectLimit = b.default_quota as number;
    if ("signup" in b) this.signupOpen = b.signup as boolean;
    if (grants) this.defaultGrants = grants;
    if ("public_url" in b) this.publicUrl = url as string | null;
    if ("world_name" in b) this.worldName = world;
    if ("default_schedules" in b) this.scheduleLimit = b.default_schedules as number;
    if (this.passwordRules && "password_min_length" in b) this.passwordRules.min_length = b.password_min_length as number;
    if (this.passwordRules && "password_classes" in b) this.passwordRules.classes = b.password_classes as number;
    if (this.coreLock && "core_locked" in b && this.coreLock.locked !== b.core_locked) {
      this.coreLock.locked = b.core_locked as boolean;
      this.coreChanges.push({ locked: this.coreLock.locked, by: viewer, at: Date.now() });
      // Broadcast core lock changes to connected admins.
      const done = this.coreLock.locked ? " locked the core." : " unlocked the core.";
      this.tell({ type: "text", ...told(this.namePart(this.obj(viewer)), done) });
    }
    return [200, this.settings()];
  }

  // -- Invitations --------------------------------------------------------------

  inviteView(i: MockInvite): Invite {
    const path = `/?invite=${encodeURIComponent(i.code)}`;
    const seconds = (ms: number) => Math.floor(ms / 1000); // Admin API timestamps use epoch seconds.
    return {
      id: i.id,
      code: i.code,
      path,
      url: this.publicUrl ? this.publicUrl.replace(/\/+$/, "") + path : null,
      uses_left: i.uses_left,
      expires_at: i.expires === null ? null : seconds(i.expires),
      note: i.note,
      created_by: this.ref(i.created_by)!,
      created_at: seconds(i.created ?? this.clock),
      used_by: [...i.used_by],
      valid: this.inviteProblem(i.code) === null,
    };
  }

  /** Validate an invite code; returns a refusal message or `null` if usable. */
  protected inviteProblem(code: string): string | null {
    const invite = this.invites.find((i) => i.code === code);
    if (!invite) return INVITE_UNKNOWN;
    if (invite.expires !== null && invite.expires <= Date.now()) return INVITE_EXPIRED;
    if (invite.uses_left !== null && invite.uses_left <= 0) return INVITE_SPENT;
    return null;
  }

  protected probeInvite(code: string): InviteProbe {
    const invite = this.inviteProblem(code) === null ? this.invites.find((i) => i.code === code) : undefined;
    return invite ? { valid: true, world: this.worldName, note: invite.note } : { valid: false };
  }

  protected createInvite(viewer: ObjId, b: Record<string, unknown>): Reply {
    const { uses = 1, expires_in_days: days = null, note = "" } = b;
    if (Object.keys(b).some((k) => !["uses", "expires_in_days", "note"].includes(k)))
      return [400, { error: "Send any of uses, expires_in_days, note. An invite needs none of them." }];
    if (uses !== null && !(Number.isInteger(uses) && (uses as number) >= 1 && (uses as number) <= 1000))
      return [400, { error: "'uses' is a whole number from 1 to 1000, or null for any number." }];
    if (days !== null && !(Number.isInteger(days) && (days as number) >= 1 && (days as number) <= 3650))
      return [400, { error: "'expires_in_days' is a whole number of days from 1 to 3650, or null for never." }];
    if (typeof note !== "string" || note.length > 200)
      return [400, { error: "'note' is text, of 200 characters at most." }];
    const id = this.nextInvite++;
    const invite: MockInvite = {
      id,
      code: `invite-${id}`,
      uses_left: uses as number | null,
      expires: days === null ? null : Date.now() + (days as number) * DAY,
      note: note.trim(),
      created_by: viewer,
      created: Date.now(),
      used_by: [],
    };
    this.invites.push(invite);
    return [201, this.inviteView(invite)];
  }

  protected revokeInvite(id: number): Reply {
    if (!this.invites.some((i) => i.id === id)) return [404, { error: `There is no invite ${id}.` }];
    this.invites = this.invites.filter((i) => i.id !== id);
    return [204];
  }

  protected me(): Me {
    const account = this.session!;
    const player = this.obj(account.player);
    const changed = this.termsChanged(account);
    return {
      login: account.login,
      player: account.player,
      name: player.name,
      wizard: player.wizard,
      quota: this.quotaOf(player.id),
      grants: this.grantsOf(player.id),
      identity: this.identityOf(account),
      has_password: account.password !== null,
      consent: {
        accepted_at: account.accepted ? new Date(account.accepted.at).toISOString() : null,
        terms_changed: changed,
      },
      ...(this.administers(player.id) ? { open_reports: this.reports.filter((r) => !r.resolved).length } : {}),
      status: this.statusOf(player.id),
      ...(this.passkeysOn ? { passkeys: this.passkeys.filter((p) => p.login === account.login).length } : {}),
    };
  }

  // -- OIDC authentication ------------------------------------------------------

  protected auth(): AuthInfo {
    const oidc = this.provider === null ? null : { name: this.provider };
    return {
      world: this.worldName,
      password: !this.oidcOnly,
      oidc,
      signup: this.signupOpen,
      consent: this.consent(),
      ...(this.mootVersion === null ? {} : { version: this.mootVersion }),
      ...(this.passkeysOn ? { passkeys: true } : {}),
      ...(this.passwordRules === null ? {} : { password_rules: { ...this.passwordRules } }),
    };
  }

  /** Validate a new password against the active rules (or legacy 8–1024 char rule); returns an error or `null`. */
  passwordProblem(password: string): string | null {
    const rules = this.passwordRules;
    if (rules === null) return password.length < 8 || password.length > 1024 ? OLD_PASSWORD_REFUSAL : null;
    // Return the formatted rule text when length or character-class checks fail.
    if (password.length < rules.min_length || passwordClasses(password) < rules.classes) return mockRuleText(rules);
    return null;
  }

  // -- Passkeys -----------------------------------------------------------------

  /** Generate and store a base64url WebAuthn challenge for a ceremony. */
  protected newChallenge(kind: "create" | "get", login: string | null): string {
    const bytes = new Uint8Array(32);
    crypto.getRandomValues(bytes);
    const value = mockBase64url(bytes);
    this.challenge = { kind, value, login };
    return value;
  }

  /** Verify and consume the stored challenge against a credential's `clientDataJSON`. */
  protected answers(credential: Record<string, unknown>, kind: "create" | "get"): boolean {
    const response = (credential.response ?? {}) as Record<string, unknown>;
    if (typeof response.clientDataJSON !== "string" || this.challenge?.kind !== kind) return false;
    let data: Record<string, unknown>;
    try {
      data = JSON.parse(new TextDecoder().decode(mockBytes(response.clientDataJSON)));
    } catch {
      return false;
    }
    const answered = data.type === `webauthn.${kind}` && data.challenge === this.challenge.value;
    this.challenge = null;
    return answered;
  }

  protected passkeyRows(account: Account): Passkey[] {
    return this.passkeys
      .filter((p) => p.login === account.login)
      .map((p) => ({
        id: p.id,
        name: p.name,
        created_at: new Date(p.created).toISOString(),
        last_used: p.lastUsed === null ? null : new Date(p.lastUsed).toISOString(),
        transports: [...p.transports],
      }));
  }

  protected registerOptions(): Reply {
    const account = this.session!;
    const player = this.obj(account.player);
    if (this.passkeys.filter((p) => p.login === account.login).length >= MAX_PASSKEYS)
      return [409, { error: TOO_MANY_PASSKEYS }];
    return [
      200,
      {
        options: {
          challenge: this.newChallenge("create", account.login),
          rp: { name: this.worldName },
          user: {
            id: mockBase64url(new TextEncoder().encode(String(account.player))),
            name: account.login,
            displayName: player.name,
          },
          pubKeyCredParams: [
            { type: "public-key", alg: -7 },
            { type: "public-key", alg: -257 },
          ],
          timeout: 300_000,
          excludeCredentials: this.passkeys
            .filter((p) => p.login === account.login)
            .map((p) => ({ type: "public-key", id: p.credential, transports: p.transports })),
          authenticatorSelection: { residentKey: "required", requireResidentKey: true, userVerification: "preferred" },
          attestation: "none",
        },
      },
    ];
  }

  protected registerPasskey(b: Record<string, unknown>): Reply {
    const account = this.session!;
    const name = passkeyName(b);
    if (name === null) return [400, { error: PASSKEY_NAME_RULE }];
    const credential = (b.credential ?? {}) as Record<string, unknown>;
    const response = (credential.response ?? {}) as Record<string, unknown>;
    if (typeof credential.rawId !== "string" || typeof response.attestationObject !== "string")
      return [400, { error: "Send the credential the browser made." }];
    if (this.challenge?.kind !== "create" || this.challenge.login !== account.login)
      return [400, { error: REGISTER_EXPIRED }];
    if (!this.answers(credential, "create")) return [400, { error: NOT_REGISTERED }];
    if (this.passkeys.some((p) => p.credential === credential.rawId)) return [409, { error: REGISTERED_ALREADY }];
    const transports = Array.isArray(response.transports) ? response.transports.map(String) : [];
    const passkey: MockPasskey = {
      id: this.nextPasskey++,
      login: account.login,
      credential: credential.rawId,
      name: name || "Passkey",
      created: (this.clock += 60_000),
      lastUsed: null,
      transports,
    };
    this.passkeys.push(passkey);
    return [201, this.passkeyRows(account).find((p) => p.id === passkey.id)];
  }

  protected deletePasskey(id: number): Reply {
    const account = this.session!;
    const mine = this.passkeys.filter((p) => p.login === account.login);
    const passkey = mine.find((p) => p.id === id);
    if (!passkey) return [404, { error: `You have no passkey ${id}.` }];
    if (account.password === null && !account.identity && mine.length === 1) return [409, { error: LAST_WAY_IN }];
    this.passkeys = this.passkeys.filter((p) => p !== passkey);
    return [204];
  }

  /**
   * Build discoverable passkey login options (identical whether or not the login exists).
   * If a login is provided, bind it to the challenge so the returned credential must belong to that account.
   */
  protected loginOptions(b: Record<string, unknown>): Reply {
    const login = typeof b.login === "string" && b.login.trim() ? b.login.trim().toLowerCase() : null;
    return [
      200,
      {
        options: {
          challenge: this.newChallenge("get", login),
          timeout: 300_000,
          userVerification: "preferred",
          allowCredentials: [],
        },
      },
    ];
  }

  protected passkeyLogin(b: Record<string, unknown>): Reply {
    const credential = (b.credential ?? {}) as Record<string, unknown>;
    if (this.challenge?.kind !== "get") return [400, { error: NO_CEREMONY }];
    const login = this.challenge.login;
    const passkey = this.passkeys.find((p) => p.credential === credential.rawId);
    if (!this.answers(credential, "get") || !passkey) return [401, { error: PASSKEY_UNKNOWN }];
    const account = this.accounts.find((a) => a.login === passkey.login);
    if (!account) return [401, { error: PASSKEY_UNKNOWN }];
    if (login !== null && login !== account.login) return [401, { error: PASSKEY_NOT_THEIRS }];
    if (account.disabled) return [403, { error: ACCOUNT_DISABLED }];
    passkey.lastUsed = this.clock += 60_000;
    this.session = account;
    return [200, this.me()];
  }

  protected identityOf(account: Account): Identity | null {
    return account.identity ? { provider: account.identity.provider, username: account.identity.username } : null;
  }

  /** Simulate an OIDC provider round-trip (login, account link, or pending sign-up) and return the redirect URL. */
  signInWithProvider(
    person: { subject: string; username?: string | null },
    { invite = null, link = false }: { invite?: string | null; link?: boolean } = {},
  ): Landing {
    if (this.provider === null) throw new Error("this world has no provider to log in with");
    const provider = this.provider;
    const username = person.username ?? null;
    const found = this.accounts.find((a) => a.identity?.subject === person.subject);
    if (link && this.session) {
      const mine = this.session;
      if (found) return found === mine ? "/?linked=1" : "/?error=identity-taken";
      if (mine.identity) return "/?error=already-linked";
      mine.identity = { provider, subject: person.subject, username };
      return "/?linked=1";
    }
    if (found) {
      if (found.disabled) return "/?error=disabled";
      if (username !== null && found.identity) found.identity.username = username;
      this.session = found;
      this.pending = null;
      return "/";
    }
    if (invite !== null) {
      if (this.inviteProblem(invite) !== null) return `/?error=invite&invite=${encodeURIComponent(invite)}`;
    } else if (!this.signupOpen) return "/?error=signup-closed";
    this.pending = { subject: person.subject, username, invite, at: Date.now() };
    return "/?signup=oidc";
  }

  /** Return the active pending OIDC sign-up, clearing and returning `null` if it has expired. */
  protected waiting(): PendingSignup | null {
    const pending = this.pending;
    if (pending === null || Date.now() - pending.at > FLOW_MS) {
      this.pending = null;
      return null;
    }
    const word = (pending.username ?? "")
      .replace(/[^A-Za-z0-9_]/g, "")
      .replace(/^[0-9_]+/, "")
      .slice(0, 24);
    return {
      provider: this.provider!,
      username: pending.username,
      login: /^[A-Za-z][A-Za-z0-9_]{1,23}$/.test(word) ? word : null,
      invite: pending.invite,
      expires_at: Math.floor((pending.at + FLOW_MS) / 1000),
    };
  }

  protected completeSignup(b: Record<string, unknown>): Reply {
    const provider = this.provider!;
    const pending = this.waiting() && this.pending;
    if (!pending) return [403, { error: signInFirst(provider) }];
    const code = "invite" in b ? (b.invite === "" ? null : b.invite) : pending.invite;
    if (code !== null && typeof code !== "string") return [400, { error: "An invite is the code it came with." }];
    if (!this.signupOpen && code === null) return [403, { error: SIGNUP_CLOSED }];
    const login = typeof b.login === "string" ? b.login.trim() : "";
    if (!/^[A-Za-z][A-Za-z0-9_]{1,23}$/.test(login))
      return [400, { error: "A login is 2 to 24 letters, digits or underscores. It starts with a letter." }];
    const problem = code === null ? null : this.inviteProblem(code);
    if (problem) return [403, { error: problem }];
    if (this.accounts.some((a) => a.login === login.toLowerCase())) return [409, { error: "That login is taken." }];
    const clash = this.nameClash(login);
    if (clash) return [409, { error: clash }];
    const asked = this.consent();
    if (asked && b.accept !== true) return [400, { error: acceptFirst(asked) }];
    const account = this.makePlayer(login.toLowerCase(), login, null);
    account.identity = { provider, subject: pending.subject, username: pending.username };
    if (this.consent()) this.acceptTerms(account);
    const invite = code === null ? undefined : this.invites.find((i) => i.code === code);
    if (invite) {
      if (invite.uses_left !== null) invite.uses_left--;
      invite.used_by.push(account.login);
    }
    this.session = account;
    this.pending = null;
    return [201, { login: account.login, player: account.player, name: login }];
  }

  protected unlink(): Reply {
    const account = this.session!;
    if (!account.identity) return [404, { error: "This account has no provider linked." }];
    // A passkey also satisfies the requirement to retain at least one login method.
    const keys = this.passkeysOn && this.passkeys.some((p) => p.login === account.login);
    if (account.password === null && !keys) return [409, { error: SET_PASSWORD_FIRST }];
    account.identity = null;
    return [204];
  }

  protected setPassword(b: Record<string, unknown>): Reply {
    const account = this.session!;
    if (Object.keys(b).some((k) => k !== "password" && k !== "current"))
      return [400, { error: 'Send {"password"}, with {"current"} when the account has one.' }];
    if (b.password === null) return this.removePassword(account, b.current);
    if (typeof b.password !== "string") return [400, { error: "Give the new password, or null for none." }];
    const problem = this.passwordProblem(b.password);
    if (problem) return [400, { error: problem }];
    if (account.password !== null) {
      if (typeof b.current !== "string") return [400, { error: GIVE_CURRENT }];
      if (b.current !== account.password) return [403, { error: WRONG_CURRENT }];
    }
    account.password = b.password;
    return [204];
  }

  /** Remove `account`'s password after verifying `current`, requiring a passkey or OIDC identity as fallback (409 otherwise). */
  protected removePassword(account: Account, current: unknown): Reply {
    if (account.password === null) return [204];
    if (typeof current !== "string") return [400, { error: GIVE_CURRENT }];
    if (current !== account.password) return [403, { error: WRONG_CURRENT }];
    const keys = this.passkeysOn && this.passkeys.some((p) => p.login === account.login);
    const provider = this.provider !== null && account.identity?.provider === this.provider;
    if (!keys && !provider) return [409, { error: REMOVE_LAST }];
    account.password = null;
    return [204];
  }

  protected login(b: Record<string, unknown>): Reply {
    const login = String(b.login ?? "")
      .trim()
      .toLowerCase();
    const found = this.accounts.find((a) => a.login === login);
    if (found && found.password === null) {
      const keys = this.passkeysOn && this.passkeys.some((p) => p.login === found.login);
      if (keys) return [401, { error: "That account has no password. Log in with a passkey." }];
      return [401, { error: this.provider ? noPassword(this.provider) : "That account has no password. It can't log in here." }];
    }
    const account = found && found.password === b.password ? found : undefined;
    if (!account) return [401, { error: "Wrong login or password." }];
    if (account.disabled) return [403, { error: ACCOUNT_DISABLED }];
    this.session = account;
    return [200, this.me()];
  }

  /**
   * Validate a password or passkey sign-up request against `--oidc-only`, open/closed signup, invites, login format,
   * password rules, name clashes, consent, and daily uninvited limits.
   */
  protected mayJoin(
    b: Record<string, unknown>,
    password?: string,
  ): { refused: Reply } | { login: string; invite: MockInvite | undefined } {
    const refused = (status: number, error: string) => ({ refused: [status, { error }] as Reply });
    if (this.provider !== null && this.oidcOnly) return refused(403, oidcOnlySignup(this.provider));
    const code = b.invite === "" ? undefined : b.invite;
    if (code !== undefined && typeof code !== "string") return refused(400, "An invite is the code it came with.");
    if (!this.signupOpen && code === undefined) return refused(403, SIGNUP_CLOSED);
    const login = String(b.login ?? "").trim();
    if (!/^[A-Za-z][A-Za-z0-9_]{1,23}$/.test(login))
      return refused(400, "A login is 2 to 24 letters, digits or underscores. It starts with a letter.");
    const weak = password === undefined ? null : this.passwordProblem(password);
    if (weak) return refused(400, weak);
    const problem = code === undefined ? null : this.inviteProblem(code);
    if (problem) return refused(403, problem);
    const invite = code === undefined ? undefined : this.invites.find((i) => i.code === code);
    if (this.accounts.some((a) => a.login === login.toLowerCase())) return refused(409, "That login is taken.");
    const clash = this.nameClash(login);
    if (clash) return refused(409, clash);
    const asked = this.consent();
    if (asked && b.accept !== true) return refused(400, acceptFirst(asked));
    // Enforce the daily uninvited account limit (invites bypass this cap).
    if (!invite && this.accountsPerDay !== null && this.uninvited >= this.accountsPerDay) {
      return refused(429, TOO_MANY_ACCOUNTS);
    }
    return { login, invite };
  }

  /** Create the new player account, record terms acceptance, consume any invite, and log them in. */
  protected join(login: string, password: string | null, invite: MockInvite | undefined): Account {
    const account = this.makePlayer(login.toLowerCase(), login, password);
    if (this.consent()) this.acceptTerms(account);
    if (invite) {
      if (invite.uses_left !== null) invite.uses_left--;
      invite.used_by.push(login.toLowerCase());
    }
    this.session = account;
    return account;
  }

  protected signup(b: Record<string, unknown>): Reply {
    const password = String(b.password ?? "");
    const may = this.mayJoin(b, password);
    if ("refused" in may) return may.refused;
    if (!may.invite) this.uninvited += 1;
    this.join(may.login, password, may.invite);
    return [201, this.me()];
  }

  /** Validate sign-up fields and store pending passkey sign-up state along with WebAuthn creation options. */
  protected passkeySignupOptions(b: Record<string, unknown>): Reply {
    if (this.session) return [409, { error: LOGGED_IN }];
    const may = this.mayJoin(b);
    if ("refused" in may) return may.refused;
    const invite = typeof b.invite === "string" && b.invite ? b.invite : undefined;
    this.passkeySignupPending = { login: may.login, invite, accept: b.accept === true };
    return [
      200,
      {
        options: {
          challenge: this.newChallenge("create", may.login.toLowerCase()),
          rp: { name: this.worldName },
          user: {
            id: mockBase64url(new TextEncoder().encode(`new:${may.login.toLowerCase()}`)),
            name: may.login.toLowerCase(),
            displayName: may.login,
          },
          pubKeyCredParams: [
            { type: "public-key", alg: -7 },
            { type: "public-key", alg: -257 },
          ],
          timeout: 300_000,
          excludeCredentials: [],
          authenticatorSelection: { residentKey: "required", requireResidentKey: true, userVerification: "preferred" },
          attestation: "none",
        },
      },
    ];
  }

  /**
   * Complete a passkey sign-up: verify the challenge, re-run sign-up validation (in case state changed), reject
   * duplicate credentials, create a passwordless account, and store the passkey.
   */
  protected passkeySignup(b: Record<string, unknown>): Reply {
    if (this.session) return [409, { error: LOGGED_IN }];
    const pending = this.passkeySignupPending;
    if (!pending || this.challenge?.kind !== "create" || this.challenge.login !== pending.login.toLowerCase())
      return [400, { error: NO_SIGNUP_CEREMONY }];
    const name = passkeyName(b);
    if (name === null) return [400, { error: PASSKEY_NAME_RULE }];
    const credential = (b.credential ?? {}) as Record<string, unknown>;
    const response = (credential.response ?? {}) as Record<string, unknown>;
    if (typeof credential.rawId !== "string" || typeof response.attestationObject !== "string")
      return [400, { error: "Send the credential the browser made." }];
    if (!this.answers(credential, "create")) return [400, { error: NOT_REGISTERED }];
    this.passkeySignupPending = null;
    const may = this.mayJoin({ login: pending.login, invite: pending.invite, accept: pending.accept });
    if ("refused" in may) return may.refused;
    if (this.passkeys.some((p) => p.credential === credential.rawId)) return [409, { error: REGISTERED_ALREADY }];
    const account = this.join(may.login, null, may.invite);
    this.passkeys.push({
      id: this.nextPasskey++,
      login: account.login,
      credential: credential.rawId,
      name: name || "Passkey",
      created: (this.clock += 60_000),
      lastUsed: null,
      transports: Array.isArray(response.transports) ? response.transports.map(String) : [],
    });
    return [201, this.me()];
  }
}
