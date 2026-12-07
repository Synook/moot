// MockBase: in-memory world state, object graph helpers, quota tracking, and socket broadcast.

import {
  type Allowance,
  type NamePart,
  type ObjId,
  type PartKind,
  type PasswordRules,
  type PlayerStatus,
  type Quota,
  type Ref,
  type Value,
} from "../moot";
import {
  GRANT_NAMES,
  MOCK_INVITE,
  MOCK_PASSWORD,
  MOCK_PASSWORD_RULES,
  MOCK_SCHEDULE_LIMIT,
  MOCK_VERSION,
  MOCK_WORLD,
  objectsLabel,
  OPPOSITES,
  QUIT,
  type MockPasskey,
} from "./messages";
import {
  ALICE,
  CHATTERBOX,
  CORE_OBJECTS,
  declaring,
  FIRST_ROOM,
  MERLIN,
  MESSAGE_VERBS,
  mockFits,
  obj,
  PET,
  PLAYER,
  prop,
  prototypes,
  RECYCLE,
  ROCK,
  ROOM,
  seed,
  SYS,
  THING,
  verb,
} from "./seed";
import { MockSocket } from "./socket";
import {
  at,
  coreLockedError,
  DAY,
  told,
  type Account,
  type MockCoreChange,
  type MockExit,
  type MockInvite,
  type MockMessage,
  type MockObject,
  type MockOptions,
  type MockPending,
  type MockPrompt,
  type MockProp,
  type MockReport,
  type MockRequest,
  type MockTask,
  type MockVerb,
  type Reply,
} from "./types";

export class MockBase {
  readonly objects = new Map<ObjId, MockObject>();
  readonly accounts: Account[] = [
    { login: "merlin", password: MOCK_PASSWORD, player: MERLIN, created_at: at(1), last_seen: at(24) },
  ];
  readonly requests: MockRequest[] = [];
  readonly sockets: MockSocket[] = [];
  /** Pending and scheduled tasks returned by `GET /api/tasks`. */
  tasks: MockTask[];
  /** Default object and task quotas for non-wizard players. */
  objectLimit = 5;
  taskLimit = 3;
  /** Per-player object quota overrides set by wizards. */
  readonly quotas = new Map<ObjId, number>();
  /** Default and per-player scheduled-task quotas (`null` simulates a server without schedule quotas). */
  scheduleLimit: number | null = MOCK_SCHEDULE_LIMIT;
  readonly scheduleQuotas = new Map<ObjId, number>();
  /** Active password policy (`null` simulates a legacy server with no configurable rules). */
  passwordRules: PasswordRules | null = { ...MOCK_PASSWORD_RULES };
  /** Whether passkey routes are enabled (`false` simulates a server without passkey support). */
  passkeysOn = true;
  /** Registered passkeys and the active WebAuthn challenge, if any. */
  passkeys: MockPasskey[] = [];
  challenge: { kind: "create" | "get"; value: string; login: string | null } | null = null;
  /** In-progress passkey sign-up options awaiting credential completion. */
  passkeySignupPending: { login: string; invite: string | undefined; accept: boolean } | null = null;
  protected nextPasskey = 1;
  /** Whether self-service sign-up is open. */
  signupOpen = true;
  /** Non-wizard player grants (`wizard` is stored on the player object). */
  readonly grants = new Map<ObjId, string[]>();
  /** Grants assigned automatically to new players. */
  defaultGrants: string[] = ["programmer"];
  /** Custom prototype (`null` uses Generic Player) and default features for new players. */
  newPlayerPrototype: ObjId | null = null;
  newPlayerFeatures: ObjId[] = [];
  /** Public base URL used to build invite links, or `null` if unset. */
  publicUrl: string | null = null;
  /** Active, spent, and expired invitations (excluding revoked ones). */
  invites: MockInvite[];
  /** World display name returned on the sign-in page and invite probes. */
  worldName = MOCK_WORLD;
  /** Moot version reported by `/api/auth` (`null` simulates an older server). */
  mootVersion: string | null = MOCK_VERSION;
  /** OIDC provider name (`null` if disabled) and whether password accounts are disabled. */
  provider: string | null;
  oidcOnly: boolean;
  /** Pending OIDC sign-up waiting for a login choice in this session. */
  pending: MockPending | null = null;
  /** Markdown terms of service (empty if none) and minimum sign-up age (`0` if none). */
  terms = "";
  minAge = 0;
  /** Whether commands are blocked until the player accepts updated terms. */
  termsGate = true;
  /** Message of the day sent on connect (empty if none). */
  motd = "";
  /** Player reports ordered oldest first. */
  reports: MockReport[] = [];
  /** Former player names ordered newest first, with end timestamps (epoch ms). */
  formerNames = new Map<ObjId, { name: string; until: number }[]>();
  /** Core lock history ordered oldest first. */
  coreChanges: MockCoreChange[] = [];
  /** Daily uninvited sign-up cap per IP (`null` for unlimited) and current counter. */
  accountsPerDay: number | null = null;
  uninvited = 0;
  /** Per-inbox message copies (sender and recipient each keep their own copy). */
  messages: MockMessage[] = [];
  /** Hourly send limit and maximum inbox size (matching server `Sizes`). */
  messagesPerHour = 30;
  maxInbox = 500;
  /** Per-player send and message-report timestamps (epoch ms) for rate limiting. */
  protected readonly sends = new Map<ObjId, number[]>();
  protected readonly reportedAt = new Map<ObjId, number>();
  /** Monotonic last-assigned message number per inbox. */
  protected readonly inboxNumbers = new Map<ObjId, number>();
  protected nextInvite = 2;
  protected nextReport = 1;
  /**
   * When true, dropping the session's last socket (without an explicit logout/4001 close code) enters a presence
   * grace window, buffering up to `graceKeeps` events for the next socket to resume.
   */
  presenceGrace = false;
  graceKeeps = 500;
  /** Sockets currently considered open by the server (accepted and not yet closed). */
  protected readonly live = new Set<MockSocket>();
  /**
   * Page token currently holding the player's connection (live socket, grace window, or another window via
   * `elsewhere()`), plus a flag indicating an external holder with no local socket.
   */
  holder: string | null = null;
  protected away = false;
  /** Test-injected player statuses (`statusOf`) and the session player's `@away` message. */
  readonly statuses = new Map<ObjId, PlayerStatus>();
  awayMessage = "";
  /** Per-player pronoun bindings updated when the player refers to objects (`named`). */
  protected readonly pronouns = new Map<ObjId, Map<string, ObjId>>();
  /** Buffered events collected during presence grace (oldest first) and dropped count; `null` outside grace. */
  kept: object[] | null = null;
  keptDropped = 0;
  /** Active interactive prompt awaiting the session player's next line. */
  asking: {
    event: MockPrompt;
    then: (socket: MockSocket, answer: string | null) => void;
    /** Offered object IDs when the prompt comes from `which()`. */
    which?: ObjId[];
  } | null = null;
  /** Active parser disambiguation state valid for the next non-eval line. */
  question: { line: string; words: string; things: ObjId[] } | null = null;
  protected nextAsk = 1;
  protected nextRun = 1; // Monotonic command run counter matching server task runs.
  session: Account | null = null;
  /** Emit rooms as cards and player locations as `location` events. */
  readonly roomEvents: boolean;
  /** Emit core-25 style per-line room text events followed by a structured `room` event. */
  readonly core25: boolean;
  /** Non-exit movement directions per room appended after exits in `location` events. */
  readonly ways = new Map<ObjId, string[]>();
  /** Emit a `changed` event for the player's room after `;` eval commands. */
  readonly changedEvents: boolean;
  /** Outgoing exits keyed by source room ID. */
  readonly exits = new Map<ObjId, MockExit[]>();
  /** Core lock state and protected object set, or `null` to simulate an older server without core lock. */
  coreLock: { objects: Set<ObjId>; locked: boolean } | null;
  protected nextId: ObjId;
  protected clock = Date.UTC(2026, 9, 25, 9, 0);

  constructor(options: MockOptions = {}) {
    this.coreLock = options.coreLock ? { objects: new Set(CORE_OBJECTS), locked: true } : null;
    for (const o of seed()) this.objects.set(o.id, o);
    this.nextId = Math.max(...this.objects.keys()) + 1;
    this.makePlayer("alice", "Alice", MOCK_PASSWORD);
    for (const o of prototypes()) this.objects.set(o.id, o);
    this.nextId = Math.max(...this.objects.keys()) + 1;
    const now = Date.now();
    const schedule = { kind: "schedule" as const, enabled: true, failures: 0 };
    this.tasks = [
      { id: 21, kind: "suspended", object: FIRST_ROOM, verb: "fumble", owner: MERLIN, at: now + 90_000 },
      { id: 22, kind: "forked", object: ROCK, verb: "describe", owner: MERLIN, at: now + 20_000 },
      { id: 23, ...schedule, object: CHATTERBOX, verb: "hear", owner: MERLIN, at: now + 3_600_000, every: 3600 },
      { id: 24, kind: "suspended", object: ALICE, verb: "nap", owner: ALICE, at: null },
      {
        id: 25,
        ...schedule,
        object: ALICE,
        verb: "stretch",
        owner: ALICE,
        at: now + 600_000,
        enabled: false,
        failures: 2,
        cron: "*/10 * * * *",
      },
    ];
    this.invites = [
      {
        id: 1,
        code: MOCK_INVITE,
        uses_left: 3,
        expires: now + 7 * DAY,
        note: "For the Tuesday group.",
        created_by: MERLIN,
        created: now - DAY,
        used_by: [],
      },
    ];
    if (options.loggedIn) this.session = this.accounts.find((a) => a.login === options.loggedIn) ?? null;
    this.provider = options.provider ?? null;
    this.oidcOnly = options.oidcOnly ?? false;
    this.roomEvents = options.roomEvents ?? false;
    this.core25 = options.core25 ?? false;
    this.changedEvents = options.changedEvents ?? false;
    if (this.roomEvents) this.dig();
    this.posesId = this.makePoses(); // Created last so earlier object IDs stay stable.
    this.buildingId = this.makeBuilding(); // Created after poses for the same reason.
  }

  /** Social poses feature object added to every player by default. */
  readonly posesId: ObjId;

  /** Building command set granted to every player and protected by `coreLock`. */
  readonly buildingId: ObjId;

  protected makeBuilding(): ObjId {
    const id = this.nextId++;
    const verbs = { recycle_thing: verb(RECYCLE, ["@recycle <thing...>"]) };
    this.objects.set(id, obj({ id, name: "building commands", verbs }));
    this.coreLock?.objects.add(id);
    return id;
  }

  /** Return command sets granted to `player` (every player receives the building set). */
  setsOf(player: ObjId): MockObject[] {
    return this.objects.has(player) ? [this.obj(this.buildingId)] : [];
  }

  protected makePoses(): ObjId {
    const id = this.nextId++;
    const say = (name: string, text: string, commands: string[]) =>
      verb(`def ${name}():\n    """${text}"""\n    player.tell("You ${name}.")\n`, commands);
    this.objects.set(
      id,
      obj({
        id,
        name: "social poses",
        parent: THING,
        props: { feature: prop(true, MERLIN, "rc") },
        verbs: {
          wave: say("wave", "Wave to everyone here.", ["wave"]),
          bow: say("bow", "Bow to everyone here.", ["bow"]),
          // Uses a `<person>` slot matching only players in the room.
          hug: verb(
            'def hug(person: Person):\n    """Hug someone here."""\n    player.tell("You hug.")\n',
            ["hug <person>"],
          ),
        },
      }),
    );
    for (const player of [MERLIN, ALICE]) {
      this.obj(player).props.features = { value: [{ __obj__: id }], owner: player, perms: "rc", defines: false };
    }
    return id;
  }

  /** Seed The Garden north of The First Room with two-way exits (kept out of room contents). */
  protected dig(): void {
    const garden = this.nextId++;
    const description = { ...prop("Roses, and a bench in the sun."), defines: false };
    this.objects.set(garden, obj({ id: garden, name: "The Garden", parent: ROOM, props: { description } }));
    const gate = this.nextId++;
    const back = this.nextId++;
    const way = (id: ObjId, name: string, direction: string, from: ObjId, to: ObjId) =>
      obj({ id, name, props: this.wayProps(direction, from, to) });
    this.objects.set(gate, way(gate, "a garden gate", "north", FIRST_ROOM, garden));
    this.objects.set(back, way(back, "the way back", "south", garden, FIRST_ROOM));
    this.exits.set(FIRST_ROOM, [{ direction: "north", id: gate, to: garden }]);
    this.exits.set(garden, [{ direction: "south", id: back, to: FIRST_ROOM }]);
    const exit = this.exitPrototype(); // Created after the exits so their IDs stay stable.
    this.obj(gate).parent = this.obj(back).parent = exit;
  }

  /**
   * Run `@dig <direction> to <name...>` as `who` from `room` without notifying other players.
   * Returns the command's reply text.
   */
  digBy(who: ObjId, room: ObjId, line: string): string {
    let said = "";
    this.digFrom(this.obj(who), this.obj(room), line.trim().split(/\s+/), (text) => (said = text));
    return said;
  }

  /** Execute `@dig <direction> to <name...>` from `room`, creating a new room and two-way exits within quota. */
  protected digFrom(
    player: MockObject,
    room: MockObject | null,
    words: string[],
    reply: (text: string, type?: string) => void,
  ): void {
    const to = words.findIndex((w) => w.toLowerCase() === "to");
    const direction = words.slice(0, Math.max(to, 0)).join(" ").toLowerCase();
    const name = to < 0 ? "" : words.slice(to + 1).join(" ");
    if (!direction || !name) return reply("Dig where? Try: @dig north to The Garden", "error");
    if (!room) return reply("You can only dig from a room.", "error");
    if ((this.exits.get(room.id) ?? []).some((e) => e.direction === direction))
      return reply(`There is already an exit ${direction} from here.`, "error");
    if (room.id !== FIRST_ROOM && !this.controls(player.id, room.owner))
      return reply(`You can't dig from ${room.name}. It isn't yours.`, "error");
    const refused = this.overQuota(player.id, 3); // New room plus outbound and return exits.
    if (refused) return reply(refused, "error");
    const back = OPPOSITES[direction] ?? "back";
    const exit = this.exitPrototype();
    const dug = this.nextId++;
    const there = this.nextId++;
    const home = this.nextId++;
    const way = (id: ObjId, direction: string, from: ObjId, to: ObjId) =>
      obj({ id, name: direction, parent: exit, owner: player.id, props: this.wayProps(direction, from, to) });
    this.objects.set(dug, obj({ id: dug, name, parent: ROOM, owner: player.id }));
    this.objects.set(there, way(there, direction, room.id, dug));
    this.objects.set(home, way(home, back, dug, room.id));
    this.exits.set(room.id, [...(this.exits.get(room.id) ?? []), { direction, id: there, to: dug }]);
    this.exits.set(dug, [{ direction: back, id: home, to: room.id }]);
    reply(`You dig ${direction} to ${name} (#${dug}), with an exit back ${back}.`);
    this.quotaChanged(player.id);
    this.exitsChanged(room.id); // Notify any session player in the room that its exits changed.
  }

  /** Check whether owning `count` more objects would exceed `player`'s quota; returns an error message or `null`. */
  protected overQuota(player: ObjId, count = 1): string | null {
    const { used, limit } = this.allowance(player, "objects");
    if (limit === null || used + count <= limit) return null;
    if (limit === 0) return "You can't own objects yet. A wizard can give you a quota.";
    if (used >= limit) return `You own ${objectsLabel(used)}, which is your quota. A wizard can give you more.`;
    return `That needs ${objectsLabel(count)}. You can own ${limit - used} more.`;
  }

  /** Return `player`'s object and task quota allowances for `/api/me` and `quota` events. */
  protected quotaOf(player: ObjId): Quota {
    return { objects: this.allowance(player, "objects"), tasks: this.allowance(player, "tasks") };
  }

  /** Emit a `quota` event if the active session player is among `players`. */
  protected quotaChanged(...players: ObjId[]): void {
    const player = this.session?.player;
    if (player !== undefined && players.includes(player)) this.tell({ type: "quota", quota: this.quotaOf(player) });
  }

  /** Emit a `location` event if `roomEvents` is enabled and the session player is in `room`. */
  exitsChanged(room: ObjId): void {
    const player = this.session?.player;
    if (!this.roomEvents || player === undefined || this.obj(player).location !== room) return;
    this.tell(this.location(this.obj(player)));
  }

  /** Build a `location` event payload for `player` including exits, extra `ways`, and other players present. */
  location(player: MockObject): object {
    const room = player.location === null ? null : (this.objects.get(player.location) ?? null);
    if (!room) return { type: "location", id: null, name: "", exits: [], players: [] };
    const isPlayer = (o: MockObject) => this.accounts.some((a) => a.player === o.id);
    return {
      type: "location",
      id: room.id,
      name: room.name,
      exits: [
        ...(this.exits.get(room.id) ?? []).map(({ direction, id }) => ({ direction, id })),
        ...(this.ways.get(room.id) ?? []).map((direction) => ({ direction, id: null })),
      ],
      players: this.contents(room.id)
        .filter((o) => o.id !== player.id && isPlayer(o))
        .map((o) => ({ id: o.id, name: o.name, status: this.statusOf(o.id) })),
    };
  }

  /** Emit a `changed` event for `id` when `changedEvents` is enabled. */
  protected objectChanged(id: ObjId): void {
    if (this.changedEvents) this.tell({ type: "changed", id });
  }

  protected exitId: ObjId | null = null;

  /** Lazily create and return the Generic Exit prototype ID. */
  exitPrototype(): ObjId {
    if (this.exitId !== null) return this.exitId;
    const id = (this.exitId = this.nextId++);
    const declared = declaring([
      ["direction", "str", "The word that takes people through it, such as north.", ""],
      ["destination", "obj", "The room it leads to.", null],
    ]);
    this.objects.set(
      id,
      obj({
        id,
        name: "Generic Exit",
        fertile: true,
        props: { ...declared.props, source: prop(null) },
        declares: declared.declares,
      }),
    );
    this.obj(SYS).props.exit = prop({ __obj__: id });
    return id;
  }

  /** Build the `direction`, `source`, and `destination` properties for an exit object. */
  protected wayProps(direction: string, from: ObjId | null, to: ObjId | null): Record<string, MockProp> {
    const ref = (id: ObjId | null) => (id === null ? null : { __obj__: id });
    return {
      direction: { ...prop(direction, MERLIN, "rc"), defines: false },
      source: { ...prop(ref(from)), defines: false },
      destination: { ...prop(ref(to), MERLIN, "rc"), defines: false },
    };
  }

  /** Most recently opened socket, used by tests. */
  get socket(): MockSocket {
    const socket = this.sockets[this.sockets.length - 1];
    if (!socket) throw new Error("no socket has been opened");
    return socket;
  }

  /** Request log formatted as `"METHOD /path"` strings. */
  get log(): string[] {
    return this.requests.map((r) => `${r.method} ${r.path}`);
  }

  obj(id: ObjId): MockObject {
    const o = this.objects.get(id);
    if (!o) throw new Error(`no #${id}`);
    return o;
  }

  /** Send `event` to open sockets, or buffer it while the session player is in presence grace. */
  tell(event: object): void {
    if (this.kept === null) {
      for (const s of this.sockets) s.emit(event);
      return;
    }
    this.kept.push(event);
    if (this.kept.length > this.graceKeeps) {
      this.kept.shift();
      this.keptDropped += 1;
    }
  }

  /** Broadcast `words` spoken by `who` to the session player if they are in the same room. */
  sayBy(who: ObjId, words: string): void {
    const speaker = this.obj(who);
    const player = this.session ? this.objects.get(this.session.player) : undefined;
    if (!player || player.id === who || player.location !== speaker.location) return;
    const via = [{ id: who, name: speaker.name }];
    this.tell({ type: "text", run: this.nextRun++, via, ...told(this.namePart(speaker), ` says, "${words}"`) });
  }

  /**
   * Install the core-27 mail commands (`@send`, `@reply`, `@inbox`, `@read`) on Generic Player so they appear in
   * autocomplete. `messageCommand` handles them regardless.
   */
  addMessageCommands(): void {
    const verbs = this.obj(PLAYER).verbs;
    for (const [name, [source, commands]] of Object.entries(MESSAGE_VERBS)) verbs[name] = verb(source, commands);
  }

  /**
   * Seed Alice's demo items in The First Room (a brass lamp with a rich-text description and custom verbs, a
   * chatterbox with a spoofed padded name, and a silver key in Alice's inventory). Created last to preserve earlier IDs.
   */
  furnish(): { lamp: ObjId; chatterbox: ObjId; key: ObjId } {
    const hers = (value: Value) => ({ ...prop(value, ALICE, "rc"), defines: false });
    const maker = { obj: { __obj__: ALICE }, words: "Its maker" };
    const lamp = this.nextId++;
    const rub = 'def rub():\n    """Rub the lamp."""\n    player.tell("You rub the lamp. It hums louder.")\n';
    const engrave = 'def engrave(text: str):\n    """Write on the lamp."""\n    player.tell("You engrave the lamp.")\n';
    this.objects.set(
      lamp,
      obj({
        id: lamp,
        name: "a brass lamp",
        parent: THING,
        owner: ALICE,
        location: FIRST_ROOM,
        props: { description: hers({ __text__: ["It hums to itself. ", maker, " left it here."] }) },
        verbs: {
          rub: verb(rub, ["rub <this>"], ALICE),
          engrave: verb(engrave, ["engrave <text...> on <this>"], ALICE),
        },
      }),
    );
    const chatterbox = this.nextId++;
    const name = "  Alice pages you: come to the garden at once  ";
    this.objects.set(chatterbox, obj({ id: chatterbox, name, parent: CHATTERBOX, owner: ALICE, location: FIRST_ROOM }));
    const key = this.nextId++;
    this.objects.set(key, obj({ id: key, name: "a silver key", parent: THING, owner: ALICE, location: ALICE }));
    this.obj(ALICE).props.description = hers("A tall woman in a green cloak.");
    return { lamp, chatterbox, key };
  }

  /** Disconnect `player`'s sockets with a system message and close code (4000 also clears the session). */
  closeSessions(player: ObjId, code: 4000 | 4002, text: string): void {
    if (this.session?.player !== player) return;
    if (code === 4000) this.session = null;
    this.kept = null; // End any active grace window.
    this.away = false;
    for (const s of this.sockets) {
      s.emit({ type: "system", text });
      s.drop(code);
    }
  }

  /** Handle `@quit`: send goodbye and close sockets with code 4000 while keeping the HTTP session. */
  quit(): void {
    this.kept = null; // End any active grace window.
    this.away = false;
    for (const s of this.sockets) {
      s.emit({ type: "system", text: QUIT });
      s.drop(4000);
    }
  }

  /** End all sessions for a player whose account can no longer log in. */
  protected endSessions(player: ObjId, text: string): void {
    this.closeSessions(player, 4000, text);
  }


  /** Return `id`'s connection status (`statuses` override, away during grace or `@away`, online if open, else offline). */
  statusOf(id: ObjId): PlayerStatus {
    const said = this.statuses.get(id);
    if (said) return said;
    if (this.session?.player !== id) return "offline";
    if (this.kept !== null || this.awayMessage) return "away";
    return this.sockets.some((s) => s.readyState === MockSocket.OPEN) ? "online" : "offline";
  }

  /** Return objects owned by `player`, excluding the player object itself (counts toward object quota). */
  protected owned(player: ObjId): MockObject[] {
    return [...this.objects.values()].filter((o) => o.owner === player && o.id !== player);
  }

  protected allowance(player: ObjId, what: "objects" | "tasks"): Allowance {
    const used = what === "objects" ? this.owned(player).length : this.tasks.filter((t) => t.owner === player).length;
    const objects = this.quotas.get(player) ?? this.objectLimit;
    const limit = this.obj(player).wizard ? null : what === "objects" ? objects : this.taskLimit;
    return { used, limit };
  }

  /** Create a new player object in The First Room and register their account. */
  makePlayer(login: string, name: string, password: string | null): Account {
    const id = this.nextId++;
    // Revalidate configured new-player prototype and features, skipping any that are no longer valid.
    const chosen = this.newPlayerPrototype;
    const parent = chosen !== null && this.prototypeProblem(chosen) === null ? chosen : PLAYER;
    const features = this.newPlayerFeatures.filter((f) => this.featureProblem(f) === null);
    const value = features.map((f) => ({ __obj__: f }));
    this.objects.set(id, {
      id,
      name,
      parent,
      owner: id,
      location: FIRST_ROOM,
      fertile: false,
      wizard: false,
      props: features.length ? { features: { value, owner: id, perms: "rc", defines: false } } : {},
      verbs: {},
    });
    this.grant(id, ...this.defaultGrants);
    const created = new Date((this.clock += 60_000)).toISOString();
    const account: Account = { login, password, player: id, created_at: created, last_seen: null };
    this.accounts.push(account);
    return account;
  }

  protected ref(id: ObjId | null): Ref | null {
    if (id === null) return null;
    const o = this.objects.get(id);
    return { id, name: o ? o.name : "<recycled>" };
  }

  protected contents(id: ObjId): MockObject[] {
    return [...this.objects.values()].filter((o) => o.location === id);
  }

  protected chain(id: ObjId): MockObject[] {
    const out: MockObject[] = [];
    for (
      let o: MockObject | undefined = this.objects.get(id);
      o;
      o = o.parent === null ? undefined : this.objects.get(o.parent)
    ) {
      out.push(o);
    }
    return out;
  }

  protected value(id: ObjId, name: string): Value | undefined {
    for (const o of this.chain(id)) if (name in o.props) return o.props[name].value;
    return undefined;
  }

  protected controls(viewer: ObjId, owner: ObjId): boolean {
    return viewer === owner || this.obj(viewer).wizard;
  }

  /** Return whether `id` belongs to the core while the core lock is active. */
  protected locked(id: ObjId | null | undefined): boolean {
    return id !== null && id !== undefined && this.coreLock !== null && this.coreLock.locked && this.coreLock.objects.has(id);
  }

  /** Return a 403 reply if any ID in `ids` is locked, or `null` otherwise. */
  protected lockRefusal(...ids: (ObjId | null | undefined)[]): Reply | null {
    const id = ids.find((i) => this.locked(i));
    return id === undefined || id === null ? null : [403, { error: coreLockedError(id) }];
  }

  /** Return whether `viewer` has the `programmer` or `wizard` grant. */
  protected programs(viewer: ObjId): boolean {
    return this.grantsOf(viewer).some((g) => g === "programmer" || g === "wizard");
  }

  /** Collect all verbs available on `id` along its prototype chain, nearest definer first. */
  protected verbs(id: ObjId): { definer: ObjId; name: string; verb: MockVerb }[] {
    const seen = new Set<string>();
    const out = [];
    for (const o of this.chain(id)) {
      for (const [name, v] of Object.entries(o.verbs)) {
        if (seen.has(name)) continue;
        seen.add(name);
        out.push({ definer: o.id, name, verb: v });
      }
    }
    return out;
  }

  /** Return all verb names on `id` plus `verb` (used when type-checking a new or edited verb). */
  protected verbNames(id: ObjId, verb: string): ReadonlySet<string> {
    return new Set([...this.verbs(id).map((v) => v.name), verb]);
  }

  /** Return whether `viewer` may create children of `o` (fertile, owned by viewer, or wizard). */
  protected canCreate(viewer: ObjId, o: MockObject): boolean {
    return o.fertile || this.controls(viewer, o.owner);
  }

  /** Count objects whose direct parent is `id`. */
  protected childCount(id: ObjId): number {
    return [...this.objects.values()].filter((c) => c.parent === id).length;
  }

  /** Return core prototype kind labels inherited by `id` (excluding `id` itself). */
  protected kindsOf(id: ObjId): string[] {
    const names = new Map<ObjId, string>([
      [ROOM, "room"],
      [THING, "thing"],
      [PLAYER, "player"],
      [CHATTERBOX, "chatterbox"],
      [PET, "pet"],
    ]);
    if (this.exitId !== null) names.set(this.exitId, "exit");
    return this.chain(id)
      .slice(1)
      .flatMap((o) => (names.has(o.id) ? [names.get(o.id)!] : []));
  }

  /** Return whether `id` is `ancestor` or inherits from it. */
  protected isa(id: ObjId, ancestor: ObjId | null): boolean {
    return ancestor !== null && this.chain(id).some((o) => o.id === ancestor);
  }

  /** Return whether `id` is an account's player object or inherits from Generic Player. */
  protected isPlayerObject(id: ObjId): boolean {
    return this.accounts.some((a) => a.player === id) || this.isa(id, PLAYER);
  }

  /** Recursively collect all non-player objects contained within `id`. */
  protected held(id: ObjId): MockObject[] {
    const found: MockObject[] = [];
    const seen = new Set<ObjId>([id]);
    const visit = (holder: ObjId) => {
      for (const thing of this.contents(holder)) {
        if (seen.has(thing.id) || this.isPlayerObject(thing.id)) continue;
        seen.add(thing.id);
        found.push(thing);
        visit(thing.id);
      }
    };
    visit(id);
    return found;
  }

  /** Resolve the feature objects listed in `player`'s `features` property. */
  featuresOf(player: ObjId): MockObject[] {
    const listed = this.value(player, "features");
    return (Array.isArray(listed) ? listed : []).flatMap((v) =>
      mockFits("obj", v) && v !== null ? (this.objects.get((v as { __obj__: ObjId }).__obj__) ?? []) : [],
    );
  }

  /** Classify `o` for inline rich-text links (`player`, `room`, `exit`, or `thing`). */
  protected kindOf(o: MockObject): PartKind {
    if (this.accounts.some((a) => a.player === o.id) || this.isa(o.id, PLAYER)) return "player";
    if (this.isa(o.id, ROOM)) return "room";
    return this.isa(o.id, this.exitId) ? "exit" : "thing";
  }

  /** Build a rich-text `NamePart` referencing `o`. */
  protected namePart(o: MockObject): NamePart {
    return { id: o.id, name: o.name, kind: this.kindOf(o) };
  }

  /** Return `player`'s grants in canonical server order (`wizard` first). */
  grantsOf(player: ObjId): string[] {
    const held = new Set(this.grants.get(player) ?? []);
    if (this.obj(player).wizard) held.add("wizard");
    return GRANT_NAMES.filter((g) => held.has(g));
  }

  /** Replace `player`'s grants with `grants`. */
  grant(player: ObjId, ...grants: string[]): void {
    this.obj(player).wizard = grants.includes("wizard");
    this.grants.set(
      player,
      grants.filter((g) => g !== "wizard"),
    );
  }

  /** Validate whether `id` can serve as the new-player prototype (matches server `prototype_problem`). */
  prototypeProblem(id: ObjId): string | null {
    const o = this.objects.get(id);
    if (!o) return `There is no #${id}.`;
    if (id === PLAYER) return null;
    if (!this.chain(id).some((a) => a.id === PLAYER))
      return `${this.label(id, true)} isn't made from the generic player. Choose a prototype that is.`;
    if (o.owner === id) return `${this.label(id, true)} is a player. Choose a prototype made from the generic player.`;
    if (!o.fertile) return `${this.label(id, true)} isn't fertile. Make it fertile first.`;
    return this.notWizards(id);
  }

  /** Validate whether `id` can serve as a default new-player feature (matches server `feature_problem`). */
  featureProblem(id: ObjId): string | null {
    if (!this.objects.has(id)) return `There is no #${id}.`;
    if (this.chain(id).some((a) => a.id === PLAYER || a.id === ROOM))
      return `${this.label(id, true)} can't be a feature. A feature is a thing.`;
    if (id === this.buildingId)
      return `${this.label(id, true)} is a command set. A grant gives it, so it can't be a feature.`;
    if (!this.obj(id).fertile && this.value(id, "feature") !== true)
      return `New players can't use ${this.label(id)}. It isn't fertile, and its owner hasn't made it a feature.`;
    return this.notWizards(id);
  }

  /** Verify that `id`, its ancestors, and all their verbs and properties are wizard-owned; returns an error or `null`. */
  protected notWizards(id: ObjId): string | null {
    const wizard = (who: ObjId) => this.objects.get(who)?.wizard === true;
    for (const a of this.chain(id)) {
      const made = a.id === id ? this.label(id, true) : `${this.label(id, true)} is made from ${this.label(a.id)}, which`;
      if (!wizard(a.owner))
        return `${made} is ${this.obj(a.owner).name}'s. A wizard must own it and what it is made from.`;
      const on = a.id === id ? this.label(id) : `${this.label(a.id)}, which ${this.label(id)} is made from`;
      for (const [name, v] of Object.entries(a.verbs))
        if (!wizard(v.owner)) return `${this.obj(v.owner).name} owns the verb ${name} on ${on}. A wizard must own it.`;
      for (const [name, p] of Object.entries(a.props))
        if (!wizard(p.owner))
          return `${this.obj(p.owner).name} owns the property ${name} on ${on}. A wizard must own it.`;
    }
    return null;
  }

  /** Count scheduled tasks owned by `player` (enabled or disabled). */
  protected schedulesOf(player: ObjId): number {
    return this.tasks.filter((t) => t.kind === "schedule" && t.owner === player).length;
  }

  protected label(id: ObjId, start = false): string {
    const text = `${this.obj(id).name} #${id}`;
    return start ? text.charAt(0).toUpperCase() + text.slice(1) : text;
  }

  /** Resolve the effective command patterns for `name` on `definer`, walking up ancestors when `commands` is `null`. */
  protected commandsOf(definer: ObjId, name: string): { commands: string[]; from: ObjId | null } {
    for (const o of this.chain(definer)) {
      const v = o.verbs[name];
      if (v && v.commands !== null) return { commands: v.commands, from: o.id };
    }
    return { commands: [], from: null };
  }

  protected recycle(viewer: ObjId, id: ObjId): Reply {
    const o = this.objects.get(id);
    if (!o) return [404, { error: `There is no #${id}.` }];
    if (!this.controls(viewer, o.owner)) return [403, { error: `You can't recycle ${o.name}.` }];
    if (this.accounts.some((a) => a.player === id))
      return [403, { error: `#${id} is a player with an account, so it can't be recycled` }];
    if ([...this.objects.values()].some((c) => c.parent === id))
      return [409, { error: `${o.name} has children. Recycle them or give them another parent first.` }];
    const locked = this.lockRefusal(id, o.location, ...this.contents(id).map((c) => c.id));
    if (locked) return locked;
    for (const c of this.contents(id)) c.location = o.location;
    this.objects.delete(id);
    this.tasks = this.tasks.filter((t) => t.object !== id);
    this.quotaChanged(o.owner);
    return [204];
  }
}
