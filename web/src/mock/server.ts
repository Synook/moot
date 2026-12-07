// In-browser mock Moot server for unit tests and `npm run dev:mock`.
// Composes MockBase -> MockAccounts -> MockConsole -> MockServer (HTTP API + object/verb/prop handlers).

import { isKeyword, keywordVerbProblem } from "../keywords";
import {
  DECLARATIONS,
  isObjValue,
  type CommandList,
  type CommandScope,
  type DeclaredType,
  type Found,
  type HistoryEntry,
  type ObjectInfo,
  type ObjId,
  type OfferedCommand,
  type Overridden,
  type Possessives,
  type PropInfo,
  type Prototype,
  type Schedule,
  type Task,
  type ThingInReach,
  type ThingWhere,
  type Value,
  type Verb,
  type VerbInfo,
  type Version,
} from "../moot";
import { MockConsole } from "./console";
import { guidePage, MOCK_BUILTINS, mockGuide, mockGuideIndex } from "./guides";
import {
  CONNECT_HOW,
  EXITS,
  exitsNotWritten,
  MOCK_PASSWORD,
  notProgrammer,
  objectsLabel,
  ONLY_ADMINS,
} from "./messages";
import { docLine, mockCheck, mockFormat, mockPassThrough, mockSlots, syntaxError } from "./python";
import {
  ALICE,
  declarationsProblem,
  FIRST_ROOM,
  MERLIN,
  MOCK_NESTING,
  mockFits,
  obj,
  PLAYER,
  prop,
  ROOM,
  SYS,
} from "./seed";
import { socketClass } from "./socket";
import {
  notFound,
  PlainText,
  type MockDeclared,
  type MockObject,
  type MockProp,
  type MockTask,
  type MockVerb,
  type Reply,
} from "./types";

export * from "./guides";
export * from "./messages";
export * from "./python";
export * from "./seed";
export { MockSocket } from "./socket";
export {
  coreLockedError,
  notAChoice,
  notFound,
  PlainText,
  told,
  whichText,
  type Landing,
  type MockInvite,
  type MockMessage,
  type MockOptions,
  type MockPrompt,
  type MockReport,
  type MockRequest,
} from "./types";

export class MockServer extends MockConsole {
  /** Return a `WebSocket` constructor bound to this mock server. */
  get WebSocket(): typeof WebSocket {
    return socketClass(this);
  }

  readonly fetch = async (input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> => {
    const method = (init.method ?? "GET").toUpperCase();
    const url = new URL(
      typeof input === "string" ? input : input instanceof URL ? input.href : input.url,
      "http://mock",
    );
    const body = typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    const path = url.pathname + url.search;
    this.requests.push({ method, path, body });
    const [status, reply] = this.handle(method, url, body);
    if (reply instanceof PlainText) {
      return new Response(reply.text, { status, headers: { "Content-Type": reply.type } });
    }
    const payload = status === 204 || reply === undefined ? null : JSON.stringify(reply);
    return new Response(payload, { status, headers: { "Content-Type": "application/json" } });
  };

  // -- HTTP API -----------------------------------------------------------------

  handle(method: string, url: URL, body: unknown): Reply {
    const path = url.pathname;
    const route = (pattern: RegExp) => path.match(pattern);
    const b = (body ?? {}) as Record<string, unknown>;
    if (method === "POST" && (path === "/api/login" || path === "/api/signup")) {
      return path === "/api/login" ? this.login(b) : this.signup(b);
    }
    if (method === "POST" && path === "/api/logout") {
      this.session = null;
      this.kept = null; // End any active grace window.
      this.away = false;
      for (const s of this.sockets) {
        s.emit({ type: "system", text: "You are logged out." });
        s.drop(4000); // Close code 4000 signals explicit logout.
      }
      return [200, {}];
    }
    if (method === "GET" && path === "/api/auth") return [200, this.auth()];
    if (this.passkeysOn && method === "POST" && path === "/api/passkeys/login/options") return this.loginOptions(b);
    if (this.passkeysOn && method === "POST" && path === "/api/passkeys/login") return this.passkeyLogin(b);
    if (this.passkeysOn && method === "POST" && path === "/api/passkeys/signup/options")
      return this.passkeySignupOptions(b);
    if (this.passkeysOn && method === "POST" && path === "/api/passkeys/signup") return this.passkeySignup(b);
    if (method === "GET" && path === "/terms") return this.termsPage();
    if (method === "GET" && path === "/api/terms")
      return this.terms
        ? [200, { terms: this.terms, hash: this.termsHash() }]
        : [404, { error: "There are no terms." }];
    if (path === "/api/signup/oidc" && this.provider === null)
      return [404, { error: "This world has no provider to log in with." }];
    if (path === "/api/signup/oidc" && method === "GET") {
      const pending = this.waiting();
      return pending ? [200, pending] : [404, { error: `There is no sign-up with ${this.provider} to finish.` }];
    }
    if (path === "/api/signup/oidc" && method === "POST") return this.completeSignup(b);
    let m: RegExpMatchArray | null;
    if ((m = route(/^\/api\/invite\/([^/]+)$/)) && method === "GET") {
      return [200, this.probeInvite(decodeURIComponent(m[1]))];
    }
    if (method === "GET" && path === "/guide/index.json") return [200, mockGuideIndex()];
    if (method === "GET" && route(/^\/guide\/./)) {
      const guide = mockGuide(path);
      return guide ? [200, guide] : [404, guidePage("No such guide", "<h1>No such guide</h1>\n")];
    }
    if (this.session?.disabled) this.session = null; // Clear sessions for disabled accounts, matching the gateway.
    const viewer = this.session?.player;
    if (viewer === undefined) return [401, { error: "Not logged in." }];
    if (method === "GET" && path === "/api/me") return [200, this.me()];
    if (method === "DELETE" && path === "/api/account/identity") return this.unlink();
    if (method === "PUT" && path === "/api/account/password") return this.setPassword(b);
    if (this.passkeysOn && path.startsWith("/api/passkeys")) {
      if (method === "POST" && path === "/api/passkeys/register/options") return this.registerOptions();
      if (method === "POST" && path === "/api/passkeys/register") return this.registerPasskey(b);
      if (method === "GET" && path === "/api/passkeys") return [200, this.passkeyRows(this.session!)];
      if ((m = route(/^\/api\/passkeys\/(\d+)$/)) && method === "DELETE") return this.deletePasskey(Number(m[1]));
    }
    if (method === "POST" && path === "/api/account/accept") {
      this.acceptTerms(this.session!);
      return [204];
    }
    if (method === "GET" && path === "/api/account/export") return [200, this.exportOf(this.session!)];
    if (method === "DELETE" && path === "/api/account") return this.deleteOwnAccount(b);
    if (method === "GET" && path === "/api/objects")
      return this.search(viewer, url.searchParams.get("q") ?? "", url.searchParams.getAll("filter"), {
        from: url.searchParams.getAll("from"),
        not_from: url.searchParams.getAll("not_from"),
      });
    if (method === "POST" && path === "/api/objects") return this.create(viewer, b);
    if (method === "GET" && path === "/api/gallery") return [200, this.gallery(viewer)];
    if (method === "GET" && path === "/api/tasks") return [200, this.taskList(viewer)];
    if (method === "GET" && path === "/api/commands") return [200, this.commandList(viewer)];
    if ((m = route(/^\/api\/tasks\/([^/]+)$/)) && method === "DELETE")
      return this.kill(viewer, decodeURIComponent(m[1]));
    if (method === "POST" && path === "/api/check") {
      const on = typeof b.object === "number" && this.objects.has(b.object) ? b.object : null;
      const known = on === null ? undefined : this.verbNames(on, typeof b.verb === "string" ? b.verb : "");
      return typeof b.source === "string"
        ? [200, { diagnostics: mockCheck(b.source, known) }]
        : [400, { error: "Give a source." }];
    }
    if (method === "POST" && path === "/api/format") {
      if (!this.programs(viewer)) return [403, { error: notProgrammer(viewer) }];
      if (typeof b.source !== "string") return [400, { error: 'Format code with {"source": text}.' }];
      const formatted = mockFormat(b.source);
      return "line" in formatted
        ? [400, { error: syntaxError(formatted.line), line: formatted.line }]
        : [200, formatted];
    }
    if ((m = route(/^\/api\/objects\/(\d+)$/)) && method === "GET") return this.object(viewer, Number(m[1]));
    if ((m = route(/^\/api\/objects\/(\d+)$/)) && method === "DELETE") return this.recycle(viewer, Number(m[1]));
    if ((m = route(/^\/api\/objects\/(\d+)$/)) && method === "PATCH") return this.patch(viewer, Number(m[1]), b);
    if ((m = route(/^\/api\/objects\/(\d+)\/move$/)) && method === "POST") return this.move(viewer, Number(m[1]), b);
    if ((m = route(/^\/api\/objects\/(\d+)\/chparent$/)) && method === "POST")
      return this.chparent(viewer, Number(m[1]), b);
    if ((m = route(/^\/api\/objects\/(\d+)\/owner$/)) && method === "PUT") return this.chown(viewer, Number(m[1]), b);
    if ((m = route(/^\/api\/objects\/(\d+)\/connect$/)) && method === "POST")
      return this.connect(viewer, Number(m[1]), b);
    if ((m = route(/^\/api\/objects\/(\d+)\/verbs\/([^/]+)\/history\/(\d+)$/)) && method === "GET") {
      return this.version(Number(m[1]), decodeURIComponent(m[2]), Number(m[3]));
    }
    if ((m = route(/^\/api\/objects\/(\d+)\/verbs\/([^/]+)\/override$/)) && method === "POST") {
      return this.overrideVerb(viewer, Number(m[1]), decodeURIComponent(m[2]));
    }
    if ((m = route(/^\/api\/objects\/(\d+)\/verbs\/([^/]+)\/schedule$/))) {
      const [id, name] = [Number(m[1]), decodeURIComponent(m[2])];
      if (method === "GET") return this.getSchedule(viewer, id, name);
      if (method === "PUT") return this.putSchedule(viewer, id, name, b);
      if (method === "DELETE") return this.deleteSchedule(viewer, id, name);
    }
    if ((m = route(/^\/api\/objects\/(\d+)\/verbs\/([^/]+)$/))) {
      const [id, name] = [Number(m[1]), decodeURIComponent(m[2])];
      if (method === "GET") return this.getVerb(viewer, id, name);
      if (method === "PUT") return this.putVerb(viewer, id, name, b);
      if (method === "PATCH") return this.patchVerb(viewer, id, name, b);
      if (method === "DELETE") return this.deleteVerb(viewer, id, name);
    }
    if ((m = route(/^\/api\/objects\/(\d+)\/props$/)) && method === "POST")
      return this.addProp(viewer, Number(m[1]), b);
    if ((m = route(/^\/api\/objects\/(\d+)\/props\/([^/]+)$/))) {
      const [id, name] = [Number(m[1]), decodeURIComponent(m[2])];
      if (method === "GET") return this.getProp(viewer, id, name);
      if (method === "PUT") return this.putProp(viewer, id, name, b);
      if (method === "DELETE") return this.deleteProp(viewer, id, name);
    }
    if (path === "/api/inbox" && method === "GET") return [200, this.inboxView(viewer)];
    if ((m = route(/^\/api\/inbox\/(\d+)$/))) {
      const other = Number(m[1]);
      if (method === "GET") return this.conversationView(viewer, other, url);
      if (method === "DELETE") return this.deleteMessages(viewer, other);
      if (method === "POST") {
        const sent = this.sendMessage(viewer, other, b.text);
        if (Array.isArray(sent)) return [sent[0], { error: sent[1] }];
        const run = this.nextRun++; // Emit sender confirmation in a dedicated run, matching typed `@send`.
        for (const line of this.sentLines(other, sent.text, run)) this.tell(line);
        return [201, this.messageView(sent)];
      }
    }
    if ((m = route(/^\/api\/inbox\/(\d+)\/read$/)) && method === "POST") return this.markRead(viewer, Number(m[1]), b);
    if ((m = route(/^\/api\/inbox\/(\d+)\/(\d+)$/)) && method === "DELETE")
      return this.deleteMessages(viewer, Number(m[1]), Number(m[2]));
    if ((m = route(/^\/api\/inbox\/(\d+)\/(\d+)\/report$/)) && method === "POST")
      return this.reportMessage(viewer, Number(m[1]), Number(m[2]), b);
    if (path.startsWith("/api/admin/")) {
      if (!this.administers(viewer)) return [403, { error: ONLY_ADMINS }];
      if (path === "/api/admin/players" && method === "GET") return [200, this.players()];
      if (path === "/api/admin/usage" && method === "GET") return [200, this.usage()];
      if ((m = route(/^\/api\/admin\/players\/(\d+)$/)) && method === "PUT")
        return this.setPlayer(viewer, Number(m[1]), b);
      if ((m = route(/^\/api\/admin\/players\/(\d+)$/)) && method === "DELETE")
        return this.deletePlayer(viewer, Number(m[1]), b);
      if ((m = route(/^\/api\/admin\/players\/(\d+)\/boot$/)) && method === "POST") return this.boot(Number(m[1]));
      if ((m = route(/^\/api\/admin\/players\/(\d+)\/export$/)) && method === "GET") {
        const account = this.accounts.find((a) => a.player === Number(m![1]));
        return account ? [200, this.exportOf(account)] : [404, { error: `#${m[1]} is not a player with an account` }];
      }
      if (path === "/api/admin/reports" && method === "GET")
        return [200, [...this.reports].reverse().map((r) => this.reportView(r))]; // Newest first.
      if ((m = route(/^\/api\/admin\/reports\/(\d+)\/resolve$/)) && method === "POST")
        return this.resolveReport(Number(m[1]), viewer, b);
      if ((m = route(/^\/api\/admin\/reports\/(\d+)$/)) && method === "DELETE") return this.deleteReport(Number(m[1]));
      if (path === "/api/admin/settings" && method === "GET") return [200, this.settings()];
      if (path === "/api/admin/settings" && method === "PUT") return this.setSettings(viewer, b);
      if (path === "/api/admin/invites" && method === "GET")
        return [200, [...this.invites].reverse().map((i) => this.inviteView(i))]; // Newest first.
      if (path === "/api/admin/invites" && method === "POST") return this.createInvite(viewer, b);
      if ((m = route(/^\/api\/admin\/invites\/(\d+)$/)) && method === "DELETE") return this.revokeInvite(Number(m[1]));
    }
    return notFound();
  }

  /** Search objects by name or `#id` with `mine`/`creatable` filters and `from`/`not_from` ancestry constraints. */
  private search(viewer: ObjId, q: string, filters: string[], ancestry: Record<"from" | "not_from", string[]>): Reply {
    const unknown = filters.find((f) => f !== "creatable" && f !== "mine");
    if (unknown !== undefined)
      return [400, { error: `there is no filter '${unknown}': the filters are creatable and mine` }];
    const ids: Record<"from" | "not_from", ObjId[]> = { from: [], not_from: [] };
    for (const key of ["from", "not_from"] as const) {
      for (const given of ancestry[key]) {
        if (!/^[0-9]{1,18}$/.test(given))
          return [400, { error: `Give '${key}' as an object's number, such as ${key}=12.` }];
        if (!this.objects.has(Number(given))) return [400, { error: `#${Number(given)} is not a valid object` }];
        ids[key].push(Number(given));
      }
    }
    const needle = q.trim().toLowerCase();
    const hash = needle.match(/^#(\d+)$/);
    const found: Found[] = [...this.objects.values()]
      .filter((o) => (hash ? o.id === Number(hash[1]) : o.name.toLowerCase().includes(needle)))
      .filter((o) => !filters.includes("mine") || o.owner === viewer)
      .filter((o) => !filters.includes("creatable") || this.canCreate(viewer, o))
      .filter((o) => ids.from.every((a) => this.isa(o.id, a)) && !ids.not_from.some((a) => this.isa(o.id, a)))
      .sort((a, b) => a.id - b.id)
      .slice(0, 50)
      .map((o) => ({
        id: o.id,
        name: o.name,
        location: this.ref(o.location),
        owner: this.ref(o.owner)!,
        fertile: o.fertile,
        can_create: this.canCreate(viewer, o),
        children: this.childCount(o.id),
      }));
    return [200, found];
  }

  private object(viewer: ObjId, id: ObjId): Reply {
    const o = this.objects.get(id);
    if (!o) return [404, { error: `There is no #${id}.` }];
    const props: PropInfo[] = [];
    const seen = new Set<string>();
    const chain = this.chain(id);
    for (const holder of chain) {
      for (const [name, p] of Object.entries(holder.props)) {
        if (seen.has(name)) continue;
        seen.add(name);
        const definer = [...chain].reverse().find((c) => c.props[name]?.defines) ?? holder;
        const def = definer.props[name];
        const readable = def.perms.includes("r") || this.controls(viewer, def.owner);
        const declaration = this.declaration(id, name);
        props.push({
          name,
          ...(readable ? { value: p.value } : {}),
          owner: this.ref(def.owner)!,
          perms: def.perms,
          defined_on: definer.id,
          readable,
          writable:
            !this.locked(id) &&
            (def.perms.includes("w") || this.controls(viewer, o.owner) || this.controls(viewer, def.owner)),
          ...(this.coreLock === null ? {} : { locked: this.locked(id) }),
          declared: declaration
            ? {
                type: declaration.type,
                description: declaration.description,
                ...(declaration.default === undefined ? {} : { default: declaration.default }),
              }
            : null,
        });
      }
    }
    // Sort verbs case-insensitively by name, matching the server.
    const key = (v: { name: string }) => v.name.toLowerCase();
    const named = this.verbs(id).sort((a, b) => (key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0));
    const verbs: VerbInfo[] = named.map(({ definer, name, verb: v }) => ({
      name,
      owner: this.ref(v.owner)!,
      perms: v.perms,
      ...this.commandsView(definer, name),
      defined_on: definer,
      readable: v.perms.includes("r") || this.controls(viewer, v.owner),
      editable: this.controls(viewer, v.owner) && !this.locked(definer),
    }));
    // Populate room `exits` dynamically; only wizards (or the property owner) may write it directly.
    const exits = this.isa(id, ROOM) ? props.find((p) => p.name === EXITS) : undefined;
    if (exits) {
      if (exits.readable) exits.value = (this.exits.get(id) ?? []).map((e) => ({ __obj__: e.id }));
      exits.writable = this.controls(viewer, exits.owner.id) && !this.locked(id);
    }
    const info: ObjectInfo = {
      id,
      name: o.name,
      parent: this.ref(o.parent),
      owner: this.ref(o.owner)!,
      location: this.ref(o.location),
      contents: this.contents(id).map((c) => this.ref(c.id)!),
      children: [...this.objects.values()].filter((c) => c.parent === id).map((c) => this.ref(c.id)!),
      fertile: o.fertile,
      can_create: this.canCreate(viewer, o),
      wizard: o.wizard,
      ...(this.coreLock === null ? {} : { locked: this.locked(id) }),
      kinds: this.kindsOf(id),
      room: this.isa(id, ROOM),
      props,
      verbs,
      declared: this.declarations(id)
        .filter((d) => this.value(id, d.name) !== undefined) // Only list declarations for properties present on the object.
        .map((d) => d.name),
    };
    return [200, info];
  }

  /**
   * Merge property declarations along `id`'s prototype chain from farthest ancestor to self (nearer entries override
   * farther ones in place). Combines built-in `declares` with valid entries from each object's `declarations` prop.
   */
  private declarations(id: ObjId): MockDeclared[] {
    const merged = new Map<string, MockDeclared>();
    for (const o of this.chain(id).reverse()) {
      for (const d of o.declares ?? []) merged.set(d.name, d);
      const own = o.props[DECLARATIONS]?.value;
      if (typeof own !== "object" || own === null || Array.isArray(own)) continue;
      for (const [name, d] of Object.entries(own)) {
        if (declarationsProblem({ [name]: d }) !== null) continue;
        const { type, description, ...rest } = d as { type: DeclaredType; description?: string; default?: Value };
        merged.set(name, { name, type, description: description ?? "", ...rest });
      }
    }
    return [...merged.values()];
  }

  private declaration(id: ObjId, name: string): MockDeclared | null {
    return this.declarations(id).find((d) => d.name === name) ?? null;
  }

  /** List gallery prototypes the viewer can create children from, sorted by child count descending then ID. */
  private gallery(viewer: ObjId): Prototype[] {
    return [...this.objects.values()]
      .filter((o) => (o.gallery || o.props.gallery?.value === true) && this.canCreate(viewer, o))
      .map((o) => ({
        id: o.id,
        name: o.name,
        description: String(this.value(o.id, "description") ?? ""),
        owner: this.ref(o.owner)!,
        declared: this.declarations(o.id),
        children: this.childCount(o.id),
        fertile: o.fertile,
        can_create: true,
        room: this.isa(o.id, ROOM),
      }))
      .sort((a, b) => b.children - a.children || a.id - b.id);
  }

  /** Validate `value` against declared property `type`; returns an error message or `null`. */
  private misfit(name: string, type: DeclaredType, value: unknown): string | null {
    return mockFits(type, value) ? null : `${name} is declared ${type}, and ${JSON.stringify(value)} is not one.`;
  }

  private create(viewer: ObjId, b: Record<string, unknown>): Reply {
    if (!Number.isInteger(b.parent)) return [400, { error: "Give a parent." }];
    const parent = this.objects.get(b.parent as ObjId);
    if (!parent) return [404, { error: `There is no #${String(b.parent)}.` }];
    if (!parent.fertile && !this.controls(viewer, parent.owner))
      return [403, { error: `You can't make things from ${parent.name}.` }];
    const name = typeof b.name === "string" ? b.name.trim() : "";
    if (!name) return [400, { error: "Give the new object a name." }];
    if (b.where !== "inventory" && b.where !== "here" && b.where !== "nowhere")
      return [400, { error: "Choose where: inventory, here or nowhere." }];
    const props = (b.props ?? {}) as Record<string, unknown>;
    if (typeof props !== "object" || Array.isArray(props)) return [400, { error: "Give props as a dict." }];
    for (const [prop, value] of Object.entries(props)) {
      const declared = this.declaration(parent.id, prop);
      if (!declared) return [400, { error: `${parent.name} declares no property ${prop}.` }];
      const misfit = this.misfit(prop, declared.type, value);
      if (misfit) return [400, { error: misfit }];
    }
    const quota = this.allowance(viewer, "objects");
    if (quota.limit !== null && quota.used >= quota.limit)
      return [429, { error: `You own ${objectsLabel(quota.used)}, which is your quota.` }];
    const location = b.where === "nowhere" ? null : b.where === "inventory" ? viewer : this.obj(viewer).location;
    if (location === null && b.where === "here") return [400, { error: "You are nowhere, so there is no here." }];
    for (const prop of ["name", ...Object.keys(props)]) {
      const veto = this.setterVeto(parent.id, prop); // Check setter vetoes inherited from the parent.
      if (veto !== null) return [409, { error: veto }];
    }
    const id = this.nextId++;
    const own: Record<string, MockProp> = {};
    for (const [prop, value] of Object.entries(props)) {
      const definer = this.chain(parent.id).find((o) => o.props[prop]?.defines);
      own[prop] = { value: value as Value, owner: viewer, perms: definer?.props[prop].perms ?? "r", defines: false };
    }
    this.objects.set(id, obj({ id, name, parent: parent.id, owner: viewer, location, props: own }));
    this.quotaChanged(viewer);
    return [201, this.object(viewer, id)[1]];
  }

  /** Move an object to a new location or nowhere (`null`), enforcing ownership, cycle, and core-lock checks. */
  private move(viewer: ObjId, id: ObjId, b: Record<string, unknown>): Reply {
    const o = this.objects.get(id);
    if (!o) return [404, { error: `#${id} is not a valid object` }];
    if (Object.keys(b).join() !== "to" || (b.to !== null && !Number.isInteger(b.to)))
      return [400, { error: 'Move an object with {"to": id}, or {"to": null} for nowhere.' }];
    const to = b.to as ObjId | null;
    if (to !== null && !this.objects.has(to)) return [404, { error: `#${to} is not a valid object` }];
    if (id === viewer) return [400, { error: `#${viewer} cannot move themself: a player walks, or goes home` }];
    if (!this.controls(viewer, o.owner)) return [403, { error: `#${viewer} may not move #${id}` }];
    for (let at = to; at !== null; at = this.obj(at).location) {
      if (at === id) return [400, { error: `#${id} cannot be moved into #${to}, which is inside it` }];
    }
    const locked = this.lockRefusal(id, o.location, to); // Reject if the object or either affected container is core-locked.
    if (locked) return locked;
    o.location = to;
    if (this.roomEvents && id === this.session?.player) this.tell(this.location(o)); // Notify the session player if another actor moved them.
    return this.object(viewer, id);
  }

  /**
   * Connect or disconnect an exit matching core `connect`, `add_exit`, and `remove_exit` rules:
   * `{"from", "to"}` or `{"to"}` updates destination/source, `{"from"}` attaches to a room, and `{"from": null}`
   * detaches from the current source room.
   */
  private connect(viewer: ObjId, id: ObjId, b: Record<string, unknown>): Reply {
    const way = this.objects.get(id);
    if (!way) return [404, { error: `#${id} is not a valid object` }];
    const keys = Object.keys(b);
    if (keys.length === 0 || !keys.every((k) => k === "from" || k === "to")) return [400, { error: CONNECT_HOW }];
    if (b.from === null && "to" in b) return [400, { error: CONNECT_HOW }];
    if ("to" in b && !Number.isInteger(b.to)) return [400, { error: "Give 'to' as a room's number." }];
    if ("from" in b && b.from !== null && !Number.isInteger(b.from))
      return [400, { error: "Give 'from' as a room's number, or null for no room." }];
    const from = "from" in b ? (b.from as ObjId | null) : undefined; // undefined keeps the current source room.
    const to = "to" in b ? (b.to as ObjId) : undefined; // undefined keeps the current destination.
    for (const room of [from, to]) {
      if (typeof room === "number" && !this.objects.has(room))
        return [404, { error: `#${room} is not a valid object` }];
    }
    if (!this.isa(id, this.exitId)) return [400, { error: `#${id} is not an exit: it has no verb connect` }];
    const locked = this.lockRefusal(id, from); // Check core lock on both the exit and the target source room.
    if (locked) return locked;
    const title = (o: MockObject) => o.name.charAt(0).toUpperCase() + o.name.slice(1);
    const held = (name: string) => {
      const value = this.value(id, name);
      return typeof value === "object" && value !== null && "__obj__" in value ? Number(value.__obj__) : null;
    };
    const old = held("source");
    const wizard = this.obj(viewer).wizard;
    const owns = (o: MockObject) => wizard || o.owner === viewer;
    if (from === null) {
      // Detach from the current source room (requires room ownership or wizard).
      if (old !== null && !owns(this.obj(old)))
        return [403, { error: `You can't change the exits of ${this.obj(old).name}. It isn't yours.` }];
      if (old !== null) this.exits.set(old, (this.exits.get(old) ?? []).filter((e) => e.id !== id));
      way.props = { ...way.props, source: { ...prop(null), defines: false } };
      if (old !== null) this.exitsChanged(old);
      return this.object(viewer, id);
    }
    if (to !== undefined && !this.isa(to, ROOM))
      return [400, { error: `${title(this.obj(to))} is not a room.` }];
    if (to !== undefined && !owns(way)) return [403, { error: `You can't connect ${way.name}. It isn't yours.` }];
    const direction = String(this.value(id, "direction") || way.name);
    if (from !== undefined) {
      // Validate attaching to `from` (even when unchanged), matching server `add_exit`.
      const room = this.obj(from);
      if (!this.isa(from, ROOM))
        return [400, { error: `${title(room)} is not a room.` }];
      const other = (this.exits.get(from) ?? []).find((e) => e.direction === direction && e.id !== id);
      if (other) return [400, { error: `There is already an exit ${direction} from ${room.name}.` }];
      // Only room owners, wizards, or anyone in The First Room may attach exits (and must own the exit).
      if (!owns(room) && from !== FIRST_ROOM)
        return [403, { error: `You can't dig from ${room.name}. It isn't yours.` }];
      if (!owns(way)) return [403, { error: `You can't add ${way.name} to ${room.name}. It isn't yours.` }];
      if (old !== null && old !== from) this.exits.set(old, (this.exits.get(old) ?? []).filter((e) => e.id !== id));
    }
    const start = from === undefined ? old : from;
    const destination = to === undefined ? held("destination") : to;
    way.props = { ...way.props, ...this.wayProps(direction, start, destination) };
    way.location = null;
    if (start !== null) {
      const ways = (this.exits.get(start) ?? []).filter((e) => e.id !== id);
      this.exits.set(start, [...ways, { direction, id, to: destination }]);
    }
    if (old !== null && old !== start) this.exitsChanged(old); // Notify players in the old source room.
    if (start !== null) this.exitsChanged(start); // Notify players in the new source room.
    return this.object(viewer, id);
  }

  /**
   * Reparent an object (matching `chparent()`), enforcing ownership, fertility, cycle, child, and core-lock checks.
   * Properties inherited from the old chain that are absent from the new chain are preserved on the object.
   */
  private chparent(viewer: ObjId, id: ObjId, b: Record<string, unknown>): Reply {
    const o = this.objects.get(id);
    if (!o) return [404, { error: `#${id} is not a valid object` }];
    if (Object.keys(b).join() !== "parent" || (b.parent !== null && !Number.isInteger(b.parent)))
      return [400, { error: 'Give an object a parent with {"parent": id}, or {"parent": null} for none.' }];
    const to = b.parent as ObjId | null;
    if (to !== null && !this.objects.has(to)) return [404, { error: `#${to} is not a valid object` }];
    const wizard = this.obj(viewer).wizard;
    if (!this.controls(viewer, o.owner)) return [403, { error: `#${viewer} may not change the parent of #${id}` }];
    if (to === null && !wizard) return [403, { error: "Only a wizard makes an object with no parent." }];
    if (to !== null && !this.canCreate(viewer, this.obj(to)))
      return [403, { error: `#${viewer} may not make children of #${to}, which is neither fertile nor theirs` }];
    if (id === SYS) return [409, { error: "sys keeps the parent it has" }];
    if (!wizard && this.childCount(id) > 0)
      return [409, { error: `#${id} has children, made from it, so only a wizard may change its parent` }];
    if (to !== null && this.chain(to).some((a) => a.id === id))
      return [400, { error: `#${to} is made from #${id}, so it cannot be its parent` }];
    const locked = this.lockRefusal(id);
    if (locked) return locked;
    const had = new Map<string, MockProp>();
    for (const a of this.chain(id).slice(1)) {
      for (const [name, p] of Object.entries(a.props)) if (p.defines && !had.has(name)) had.set(name, p);
    }
    o.parent = to;
    for (const [name, p] of had) {
      if (o.props[name]?.defines || (to !== null && this.value(to, name) !== undefined)) continue;
      o.props[name] = { ...(o.props[name] ?? p), owner: p.owner, perms: p.perms, defines: true };
    }
    return this.object(viewer, id);
  }

  /**
   * Transfer object ownership (wizard-only, matching `chown()`), updating properties and verbs owned by the previous
   * owner and optionally recursively transferring owned non-player contents within the new owner's quota.
   */
  private chown(viewer: ObjId, id: ObjId, b: Record<string, unknown>): Reply {
    const o = this.objects.get(id);
    if (!o) return [404, { error: `#${id} is not a valid object` }];
    const keys = Object.keys(b);
    if (
      !keys.includes("owner") ||
      !keys.every((k) => k === "owner" || k === "contents") ||
      !Number.isInteger(b.owner) ||
      (b.contents !== undefined && typeof b.contents !== "boolean")
    )
      return [400, { error: 'Give an object an owner with {"owner": id}, and "contents": true for what it holds.' }];
    const who = b.owner as ObjId;
    if (!this.objects.has(who)) return [404, { error: `#${who} is not a valid object` }];
    if (!this.obj(viewer).wizard)
      return [403, { error: `#${viewer} may not change who owns #${id}: only a wizard's verb may` }];
    if (id === SYS) return [409, { error: `#${id} is the system object, and the core's verbs run as its owner` }];
    if (this.isPlayerObject(id)) return [409, { error: `#${id} is a player, who owns themself` }];
    const old = o.owner;
    if (old === who) return this.object(viewer, id);
    const things = [o, ...(b.contents === true ? this.held(id).filter((t) => t.owner === old) : [])];
    const locked = this.lockRefusal(...things.map((t) => t.id)); // Verify none of the affected objects are core-locked before mutating.
    if (locked) return locked;
    const quota = this.allowance(who, "objects");
    const more = things.filter((t) => t.id !== who).length;
    if (quota.limit === 0)
      return [429, { error: `#${who} may own no objects until a wizard grants them a quota` }];
    if (quota.limit !== null && quota.used + more > quota.limit)
      return [429, { error: `#${who} already owns ${quota.used} objects, and may own at most ${quota.limit}` }];
    for (const t of things) {
      t.owner = who;
      for (const p of Object.values(t.props)) if (p.owner === old) p.owner = who;
      for (const v of Object.values(t.verbs)) if (v.owner === old) v.owner = who;
    }
    return this.object(viewer, id);
  }

  /** Toggle an object's `fertile` flag (owner or wizard only). */
  private patch(viewer: ObjId, id: ObjId, b: Record<string, unknown>): Reply {
    const o = this.objects.get(id);
    if (!o) return [404, { error: `There is no #${id}.` }];
    if (Object.keys(b).length !== 1 || typeof b.fertile !== "boolean")
      return [400, { error: 'Send {"fertile": true} or {"fertile": false}.' }];
    if (!this.controls(viewer, o.owner)) return [403, { error: `You can't change the flags of ${o.name}.` }];
    const locked = this.lockRefusal(id);
    if (locked) return locked;
    o.fertile = b.fertile;
    return this.object(viewer, id);
  }

  /**
   * Build `GET /api/commands`: commands available to `viewer` in their current location (from player, held items,
   * command sets, features, room, contents, exits, plus `@commands <line>`), reachable things, possessives, and
   * connected players.
   */
  private commandList(viewer: ObjId): CommandList {
    const player = this.obj(viewer);
    const room = player.location === null ? null : (this.objects.get(player.location) ?? null);
    const ways = room ? (this.exits.get(room.id) ?? []).flatMap((e) => this.objects.get(e.id ?? -1) ?? []) : [];
    const searched: [MockObject, CommandScope][] = [
      [player, "player"],
      ...this.contents(viewer).map((o): [MockObject, CommandScope] => [o, "held"]),
      ...this.setsOf(viewer).map((o): [MockObject, CommandScope] => [o, "set"]),
      ...this.featuresOf(viewer).map((o): [MockObject, CommandScope] => [o, "feature"]),
      ...(room ? [[room, "room"] as [MockObject, CommandScope]] : []),
      ...(room ? this.contents(room.id).filter((o) => o.id !== viewer) : []).map(
        (o): [MockObject, CommandScope] => [o, "room"],
      ),
      ...ways.map((o): [MockObject, CommandScope] => [o, "exit"]),
    ];
    const commands: OfferedCommand[] = [];
    const seen = new Set<string>();
    for (const [thing, where] of searched) {
      const mine = thing.id === viewer || thing.id === room?.id;
      const anywhere = where === "set" || where === "feature"; // Command sets and features are available everywhere but cannot match `<this>` directly.
      for (const { definer, name, verb: v } of this.verbs(thing.id)) {
        for (const pattern of this.commandsOf(definer, name).commands) {
          const hasThis = pattern.split(/\s+/).includes("<this>");
          if (hasThis ? anywhere : !mine && !anywhere) continue;
          const key = `${thing.id} ${pattern}`;
          if (seen.has(key)) continue;
          seen.add(key);
          const description = v.perms.includes("r") || this.controls(viewer, v.owner) ? docLine(v.source) : "";
          const slots = mockSlots(v.source, pattern);
          commands.push({ pattern, object: this.ref(thing.id)!, scope: where, description, slots });
        }
      }
    }
    const description = "Show what a line would run, and why.";
    commands.push({ pattern: "@commands <line>", object: this.ref(SYS)!, scope: "sys", description });
    // Reachable things in resolver order (omitting hidden objects from autocomplete, though commands can still name them).
    const here = room ? [room, ...this.contents(room.id).filter((o) => o.id !== viewer && !this.hidden(room, o))] : [];
    const reach: [MockObject, ThingWhere][] = [
      [player, "player"],
      ...this.contents(viewer).map((o): [MockObject, ThingWhere] => [o, "held"]),
      ...here.map((o): [MockObject, ThingWhere] => [o, this.isa(o.id, PLAYER) ? "player" : "here"]),
      ...ways.map((o): [MockObject, ThingWhere] => [o, "exit"]),
    ];
    const things = reach.map(([o, where]): ThingInReach => {
      const aliases = this.value(o.id, "aliases");
      const named = Array.isArray(aliases) ? aliases.filter((a): a is string => typeof a === "string") : [];
      // People and objects with an `obey` verb can be addressed with orders.
      const orders = o.id !== viewer && (where === "player" || this.verbs(o.id).some((v) => v.name === "obey"));
      return { id: o.id, name: o.name, aliases: named, where, ...(orders && o.id !== room?.id ? { orders } : {}) };
    });
    // Collect items inside visible containers up to `MOCK_NESTING` levels deep.
    const listed = new Set(things.map((t) => t.id));
    let level = reach.map(([o]) => o);
    for (let step = 0; step < MOCK_NESTING; step++) {
      const next: MockObject[] = [];
      for (const holder of level.filter((o) => this.showsContents(o))) {
        for (const o of this.contents(holder.id).filter((c) => !listed.has(c.id))) {
          listed.add(o.id);
          next.push(o);
          const aliases = this.value(o.id, "aliases");
          const named = Array.isArray(aliases) ? aliases.filter((a): a is string => typeof a === "string") : [];
          things.push({ id: o.id, name: o.name, aliases: named, where: "inside", in: holder.id });
        }
      }
      level = next;
    }
    // Collect visible items carried by other players here for possessive matching (e.g., "Merlin's hat").
    for (const [person, where] of reach) {
      if (where !== "player" || person.id === viewer) continue;
      for (const o of this.contents(person.id).filter((c) => !listed.has(c.id) && !this.hidden(person, c))) {
        listed.add(o.id);
        const aliases = this.value(o.id, "aliases");
        const named = Array.isArray(aliases) ? aliases.filter((a): a is string => typeof a === "string") : [];
        things.push({ id: o.id, name: o.name, aliases: named, where: "carried", in: person.id });
      }
    }
    // Map possessive pronouns (`his`, `her`, `their`) to matching nearby players.
    const theirs = this.pronouns.get(viewer);
    const possessives: Possessives = {};
    for (const [word, pronoun] of [["his", "him"], ["her", "her"], ["their", "them"]] as const) {
      const whom = theirs?.get(pronoun);
      if (whom !== undefined && reach.some(([o, where]) => o.id === whom && where === "player" && whom !== viewer)) {
        possessives[word] = whom;
      }
    }
    // Connected players eligible for `<player>` slot completion.
    const players = [...this.objects.values()]
      .filter((o) => o.id !== PLAYER && this.isa(o.id, PLAYER) && this.statusOf(o.id) !== "offline")
      .sort((a, b) => a.id - b.id)
      .map((o): ThingInReach => ({ id: o.id, name: o.name, aliases: [], where: "player" }));
    return { commands, builtins: MOCK_BUILTINS.map((b) => ({ ...b })), things, possessives, players };
  }

  private taskList(viewer: ObjId): Task[] {
    const when = (at: number | null) => (at === null ? null : new Date(at).toISOString());
    return this.tasks
      .filter((t) => this.oversees(viewer, t.owner))
      .map((t) => ({
        id: t.id,
        kind: t.kind,
        object: this.ref(t.object)!,
        verb: t.verb,
        owner: this.ref(t.owner)!,
        ...(t.kind === "schedule"
          ? {
              next_run: when(t.at),
              enabled: t.enabled ?? true,
              failures: t.failures ?? 0,
              every: t.every ?? null,
              cron: t.cron ?? null,
            }
          : { resume_at: when(t.at) }),
      }));
  }

  private kill(viewer: ObjId, id: string): Reply {
    const task = this.tasks.find((t) => String(t.id) === id);
    if (!task) return [404, { error: `There is no task ${id}.` }];
    if (!this.oversees(viewer, task.owner)) return [403, { error: "You can't kill that task." }];
    this.tasks = this.tasks.filter((t) => t !== task);
    return [204];
  }

  // -- Schedules ----------------------------------------------------------------

  private scheduleOf(id: ObjId, name: string): MockTask | undefined {
    return this.tasks.find((t) => t.kind === "schedule" && t.object === id && t.verb === name);
  }

  private scheduleView(task: MockTask): Schedule {
    return {
      every: task.every ?? null,
      cron: task.cron ?? null,
      enabled: task.enabled ?? true,
      next_run: task.at === null ? null : new Date(task.at).toISOString(),
    };
  }

  /** Look up verb `name` on `id` (own or inherited) and verify `viewer` can read it. */
  private scheduledVerb(viewer: ObjId, id: ObjId, name: string): MockVerb | Reply {
    const v = this.objects.has(id) ? this.verbs(id).find((found) => found.name === name)?.verb : undefined;
    if (!v) return [404, { error: `#${id} has no verb ${name}.` }];
    if (!v.perms.includes("r") && !this.controls(viewer, v.owner))
      return [403, { error: "You can't read that verb." }];
    return v;
  }

  /** Return whether `viewer` can schedule `v` on `id` (verb owner, wizard, or object owner when verb has `x`). */
  private schedules(viewer: ObjId, id: ObjId, v: MockVerb): boolean {
    return this.controls(viewer, v.owner) || (this.controls(viewer, this.obj(id).owner) && v.perms.includes("x"));
  }

  private getSchedule(viewer: ObjId, id: ObjId, name: string): Reply {
    const v = this.scheduledVerb(viewer, id, name);
    if (Array.isArray(v)) return v;
    const task = this.scheduleOf(id, name);
    // Visible only to users who may schedule the verb or who own the existing schedule.
    if (!this.schedules(viewer, id, v) && !(task && this.controls(viewer, task.owner)))
      return [403, { error: "You can't see that verb's schedule." }];
    return task ? [200, this.scheduleView(task)] : [404, { error: `#${id}.${name} has no schedule.` }];
  }

  private putSchedule(viewer: ObjId, id: ObjId, name: string, b: Record<string, unknown>): Reply {
    const v = this.scheduledVerb(viewer, id, name);
    if (Array.isArray(v)) return v;
    if (!this.schedules(viewer, id, v)) return [403, { error: "You can't schedule that verb." }];
    const every = b.every;
    const cron = b.cron;
    if ((every === undefined) === (cron === undefined)) return [400, { error: "Give 'every' or 'cron', not both." }];
    if (every !== undefined && !(Number.isInteger(every) && (every as number) >= 1))
      return [400, { error: "'every' is a whole number of seconds, 1 or more." }];
    if (cron !== undefined && !(typeof cron === "string" && /^\S+( \S+){4}$/.test(cron.trim())))
      return [400, { error: "A cron expression has five fields, such as */5 * * * *." }];
    const at = Date.now() + (every === undefined ? 60_000 : (every as number) * 1000);
    const change =
      every === undefined ? { every: null, cron: (cron as string).trim() } : { every: every as number, cron: null };
    const task = this.scheduleOf(id, name);
    if (task) Object.assign(task, change, { at, owner: viewer, enabled: true, failures: 0 });
    else {
      const task = `schedule-${id}-${name}`;
      // Schedules are owned by whoever created them and count toward their quota.
      this.tasks.push({ id: task, kind: "schedule", object: id, verb: name, owner: viewer, at, ...change });
    }
    return [200, this.scheduleView(this.scheduleOf(id, name)!)];
  }

  private deleteSchedule(viewer: ObjId, id: ObjId, name: string): Reply {
    const v = this.scheduledVerb(viewer, id, name);
    if (Array.isArray(v)) return v;
    const task = this.scheduleOf(id, name);
    if (!this.schedules(viewer, id, v) && !(task && this.controls(viewer, task.owner)))
      return [403, { error: "You can't see that verb's schedule." }];
    if (!task) return [404, { error: `#${id}.${name} has no schedule.` }];
    // Schedule owner, verb owner, or wizard may unschedule.
    if (!this.controls(viewer, task.owner) && !this.controls(viewer, v.owner))
      return [403, { error: "You can't unschedule that verb." }];
    this.tasks = this.tasks.filter((t) => t !== task);
    return [204];
  }

  private findVerb(id: ObjId, name: string): MockVerb | null {
    return this.objects.get(id)?.verbs[name] ?? null;
  }

  /** Handle `GET /api/objects/{id}/verbs/{name}` for own or inherited verbs. */
  private getVerb(viewer: ObjId, id: ObjId, name: string): Reply {
    const found = this.objects.has(id) ? this.verbs(id).find((v) => v.name === name) : undefined;
    if (!found) return [404, { error: `#${id} has no verb ${name}.` }];
    const v = found.verb;
    if (!v.perms.includes("r") && !this.controls(viewer, v.owner))
      return [403, { error: "You can't read that verb." }];
    const history: HistoryEntry[] = v.history.map(({ version, author, saved_at }) => ({
      version,
      author: this.ref(author)!,
      saved_at,
    }));
    const parent = this.obj(found.definer).parent;
    const above = parent === null ? undefined : this.verbs(parent).find((up) => up.name === name);
    const inheritable = above ? this.commandsOf(above.definer, name) : null;
    const reply: Verb = {
      source: v.source,
      ...this.commandsView(found.definer, name),
      inheritable: inheritable && { commands: inheritable.commands, from: this.ref(inheritable.from) },
      owner: this.ref(v.owner)!,
      perms: v.perms,
      defined_on: found.definer,
      ...(this.coreLock === null ? {} : { locked: this.locked(found.definer) }),
      editable: this.controls(viewer, v.owner) && !this.locked(found.definer),
      deletable: found.definer === id && this.mayDeleteVerb(viewer, id, v) && !this.locked(id),
      overrides: this.overridden(viewer, found.definer, name),
      history,
    };
    return [200, reply];
  }

  /** Return effective command patterns plus inheritance metadata for `definer`'s verb `name`. */
  private commandsView(definer: ObjId, name: string): Pick<Verb, "commands" | "inherits" | "commands_from"> {
    const inherits = this.obj(definer).verbs[name]?.commands === null;
    const { commands, from } = this.commandsOf(definer, name);
    return { commands, inherits, commands_from: inherits ? this.ref(from) : null };
  }

  /** Return metadata and pass-through stub for the ancestor verb overridden by `definer`'s `name`, or `null`. */
  private overridden(viewer: ObjId, definer: ObjId, name: string): Overridden | null {
    const parent = this.obj(definer).parent;
    const above = parent === null ? undefined : this.verbs(parent).find((found) => found.name === name);
    if (!above) return null;
    const readable = above.verb.perms.includes("r") || this.controls(viewer, above.verb.owner);
    const stub = readable ? mockPassThrough(above.verb.source, name, `#${above.definer}.${name}`) : null;
    return { object: this.ref(above.definer)!, readable, pass_through: stub };
  }

  /** Handle `POST .../verbs/{name}/override`: create a local pass-through override inheriting commands and perms. */
  private overrideVerb(viewer: ObjId, id: ObjId, name: string): Reply {
    const o = this.objects.get(id);
    if (!o) return [404, { error: `There is no #${id}.` }];
    if (!this.programs(viewer)) return [403, { error: notProgrammer(viewer) }];
    if (!this.controls(viewer, o.owner)) return [403, { error: "You can't add verbs to that." }];
    const locked = this.lockRefusal(id);
    if (locked) return locked;
    if (o.verbs[name]) return [409, { error: `#${id} defines a verb '${name}' already` }];
    const above = o.parent === null ? undefined : this.verbs(o.parent).find((found) => found.name === name);
    if (!above) return [404, { error: `#${id} has no verb '${name}'` }];
    if (!above.verb.perms.includes("r") && !this.controls(viewer, above.verb.owner))
      return [403, { error: "You can't read that verb." }];
    const source = mockPassThrough(above.verb.source, name, `#${above.definer}.${name}`);
    if (source === null) return [400, { error: `#${above.definer}.${name} has no function ${name} to pass on to` }];
    this.clock += 60_000;
    const saved_at = new Date(this.clock).toISOString();
    o.verbs[name] = {
      source,
      commands: null, // Inherit command patterns from the overridden verb.
      owner: viewer,
      perms: above.verb.perms,
      history: [{ version: 1, author: viewer, saved_at, source }],
    };
    return [200, { saved: true, diagnostics: mockCheck(source) }];
  }

  /** Return whether `viewer` can delete `v` on `id` (verb owner, object owner, or wizard). */
  private mayDeleteVerb(viewer: ObjId, id: ObjId, v: MockVerb): boolean {
    return this.controls(viewer, v.owner) || this.controls(viewer, this.obj(id).owner);
  }

  private version(id: ObjId, name: string, version: number): Reply {
    const h = this.findVerb(id, name)?.history.find((e) => e.version === version);
    if (!h) return [404, { error: "No such version." }];
    const reply: Version = { version: h.version, source: h.source, author: this.ref(h.author)!, saved_at: h.saved_at };
    return [200, reply];
  }

  private putVerb(viewer: ObjId, id: ObjId, name: string, b: Record<string, unknown>): Reply {
    const o = this.objects.get(id);
    if (!o) return [404, { error: `There is no #${id}.` }];
    if (typeof b.source !== "string") return [400, { error: "Give a source." }];
    if (b.commands !== undefined && !Array.isArray(b.commands)) return [400, { error: "Commands are a list." }];
    if (b.inherits === true && b.commands !== undefined)
      return [400, { error: "Give a verb its own 'commands', or have it inherit them, not both." }];
    const overrides = o.parent !== null && this.verbs(o.parent).some((up) => up.name === name);
    if (b.inherits === true && !overrides)
      return [400, { error: `#${id}.${name} overrides no verb, so it has no commands to inherit` }];
    const existing = o.verbs[name];
    if (!this.controls(viewer, existing ? existing.owner : o.owner))
      return [403, { error: "You can't change that verb." }];
    const locked = this.lockRefusal(id);
    if (locked) return locked;
    if (!this.programs(viewer)) return [403, { error: notProgrammer(viewer) }];
    if (!/^[A-Za-z_]\w*$/.test(name)) return [400, { error: "A verb's name is a Python name." }];
    if (isKeyword(name)) return [400, { error: keywordVerbProblem(name) }];
    if (b.perms !== undefined && (typeof b.perms !== "string" || !/^[rx]*$/.test(b.perms)))
      return [400, { error: "A verb's perms are letters of rx." }];
    const diagnostics = mockCheck(b.source, this.verbNames(id, name));
    if (diagnostics.some((d) => d.code === "invalid-syntax")) return [200, { saved: false, diagnostics }];
    const v = existing ?? { source: "", commands: [], owner: viewer, perms: "rx", history: [] };
    v.source = b.source;
    // New overrides without explicit commands inherit patterns from the ancestor.
    const given = Array.isArray(b.commands) ? b.commands.map(String) : undefined;
    if (b.inherits === true || (!existing && overrides && !given?.length)) v.commands = null;
    else if (given !== undefined) v.commands = given;
    if (typeof b.perms === "string") v.perms = b.perms;
    this.clock += 60_000;
    v.history.push({
      version: (v.history[v.history.length - 1]?.version ?? 0) + 1,
      author: viewer,
      saved_at: new Date(this.clock).toISOString(),
      source: b.source,
    });
    o.verbs[name] = v;
    return [200, { saved: true, diagnostics }];
  }

  /** Update only a verb's `perms` on its defining object without recording a history version. */
  private patchVerb(viewer: ObjId, id: ObjId, name: string, b: Record<string, unknown>): Reply {
    if (Object.keys(b).length !== 1 || typeof b.perms !== "string")
      return [400, { error: "PATCH a verb with its 'perms' alone: PUT saves the rest." }];
    if (!/^[rx]*$/.test(b.perms)) return [400, { error: "A verb's perms are letters of rx." }];
    const v = this.findVerb(id, name);
    if (!v) return [404, { error: `#${id} defines no verb ${name}.` }];
    if (!this.controls(viewer, v.owner)) return [403, { error: "You can't change the perms of that verb." }];
    const locked = this.lockRefusal(id);
    if (locked) return locked;
    v.perms = [..."rx"].filter((l) => (b.perms as string).includes(l)).join("");
    return this.getVerb(viewer, id, name);
  }

  private deleteVerb(viewer: ObjId, id: ObjId, name: string): Reply {
    const v = this.findVerb(id, name);
    if (!v) return [404, { error: `#${id} has no verb ${name}.` }];
    if (!this.mayDeleteVerb(viewer, id, v)) return [403, { error: "You can't delete that verb." }];
    const locked = this.lockRefusal(id);
    if (locked) return locked;
    delete this.obj(id).verbs[name];
    return [204];
  }

  private propInfo(viewer: ObjId, id: ObjId, name: string): PropInfo | null {
    const [status, info] = this.object(viewer, id);
    return status === 200 ? ((info as ObjectInfo).props.find((p) => p.name === name) ?? null) : null;
  }

  private getProp(viewer: ObjId, id: ObjId, name: string): Reply {
    const p = this.propInfo(viewer, id, name);
    if (!p) return [404, { error: `#${id} has no property ${name}.` }];
    if (!p.readable) return [403, { error: "You can't read that property." }];
    return [200, p];
  }

  private putProp(viewer: ObjId, id: ObjId, name: string, b: Record<string, unknown>): Reply {
    const p = this.propInfo(viewer, id, name);
    if (!p) return [404, { error: `#${id} has no property ${name}.` }];
    const exits = name === EXITS && this.isa(id, ROOM);
    const locked = this.lockRefusal(id, b.perms === undefined ? null : p.defined_on);
    if (locked) return locked;
    if (exits && !p.writable) return [403, { error: exitsNotWritten(`${this.obj(id).name} (#${id})`) }];
    if (!p.writable) return [403, { error: "You can't change that property." }];
    if (!("value" in b)) return [400, { error: "Give a value." }];
    if (exits) return this.writeExits(viewer, id, b.value);
    const declared = this.declaration(id, name);
    const misfit = declared && this.misfit(name, declared.type, b.value);
    if (misfit) return [400, { error: misfit }];
    const shape = name === DECLARATIONS ? declarationsProblem(b.value) : null;
    if (shape) return [400, { error: shape }];
    const veto = b.perms === undefined ? this.setterVeto(id, name) : null;
    if (veto !== null) return [409, { error: veto }];
    if (b.perms !== undefined) {
      if (typeof b.perms !== "string" || !/^[rwc]*$/.test(b.perms))
        return [400, { error: "A property's perms are letters of rwc." }];
      if (!this.controls(viewer, p.owner.id)) return [403, { error: `You can't change the perms of ${name}.` }];
      this.obj(p.defined_on).props[name].perms = b.perms;
    }
    const o = this.obj(id);
    const own = o.props[name];
    if (own) own.value = b.value as Value;
    else o.props[name] = { value: b.value as Value, owner: p.owner.id, perms: p.perms, defines: false };
    return [200, this.propInfo(viewer, id, name)];
  }

  /**
   * Simulate property setter vetoes (`set_name`, `set_description`, `set_message`): returns the message from a
   * `fail("...")` call in the nearest setter verb along `id`'s chain, or `null`.
   */
  private setterVeto(id: ObjId, name: string): string | null {
    const setters = new Map([
      ["name", "set_name"],
      ["description", "set_description"],
    ]);
    const setter = setters.get(name) ?? (name.endsWith("_msg") ? "set_message" : null);
    const verb = setter === null ? undefined : this.chain(id).find((o) => setter in o.verbs)?.verbs[setter];
    const refusal = verb && /\bfail\((["'])(.*?)\1\)/.exec(verb.source);
    return refusal ? refusal[2] : null;
  }

  /** Allow wizards to overwrite a room's `exits` list with validated exit references. */
  private writeExits(viewer: ObjId, id: ObjId, value: unknown): Reply {
    const held = (way: ObjId, name: string) => {
      const v = this.value(way, name);
      return typeof v === "object" && v !== null && "__obj__" in v ? Number(v.__obj__) : null;
    };
    const ids = Array.isArray(value) ? value.map((v) => (isObjValue(v) ? v.__obj__ : NaN)) : null;
    if (!ids || ids.some((way) => !this.objects.has(way) || !this.isa(way, this.exitId)))
      return [400, { error: "A room's exits are a list of exits." }];
    const direction = (way: ObjId) => String(this.value(way, "direction") || this.obj(way).name);
    this.exits.set(
      id,
      ids.map((way) => ({ direction: direction(way), id: way, to: held(way, "destination") })),
    );
    return [200, this.propInfo(viewer, id, EXITS)];
  }

  private addProp(viewer: ObjId, id: ObjId, b: Record<string, unknown>): Reply {
    const o = this.objects.get(id);
    if (!o) return [404, { error: `There is no #${id}.` }];
    if (!this.controls(viewer, o.owner)) return [403, { error: "You can't add properties to that." }];
    const locked = this.lockRefusal(id);
    if (locked) return locked;
    const name = String(b.name ?? "");
    const perms = String(b.perms ?? "r");
    if (!/^[A-Za-z_]\w*$/.test(name)) return [400, { error: "A property's name is a Python name." }];
    if (!/^[rwc]*$/.test(perms)) return [400, { error: "A property's perms are letters of rwc." }];
    if (this.value(id, name) !== undefined) return [409, { error: `#${id} already has a property ${name}.` }];
    o.props[name] = { value: (b.value ?? null) as Value, owner: viewer, perms, defines: true };
    return [201, this.propInfo(viewer, id, name)];
  }

  private deleteProp(viewer: ObjId, id: ObjId, name: string): Reply {
    // Room `exits` cannot be deleted directly; disconnect individual exits instead.
    if (name === EXITS && this.isa(id, ROOM)) return [403, { error: exitsNotWritten(`${this.obj(id).name} (#${id})`) }];
    const p = this.objects.get(id)?.props[name];
    if (!p) return [404, { error: `#${id} defines no property ${name}.` }];
    if (!this.controls(viewer, p.owner)) return [403, { error: "You can't delete that property." }];
    const locked = this.lockRefusal(id);
    if (locked) return locked;
    delete this.obj(id).props[name];
    return [204];
  }
}

/**
 * Create the pre-populated mock world for `npm run dev:mock` (logged in as Merlin with room events, OIDC provider,
 * core lock history, open and resolved reports, and multi-player mail conversations).
 */
function devServer(): MockServer {
  const server = new MockServer({ loggedIn: "merlin", roomEvents: true, provider: DEV_PROVIDER, coreLock: true });
  server.presenceGrace = true;
  server.furnish();
  server.addMessageCommands();
  server.statuses.set(ALICE, "online");
  const now = Date.now();
  const hours = (n: number) => now - n * 3_600_000;
  server.formerNames.set(ALICE, [{ name: "Allie", until: hours(72) }]);
  server.coreChanges.push({ locked: false, by: MERLIN, at: hours(50) }, { locked: true, by: MERLIN, at: hours(49) });
  server.report(ALICE, "Someone keeps leaving a rock where everyone trips over it.", FIRST_ROOM);
  const gate = server.report(ALICE, "The garden gate squeaks.", null);
  server.resolve(gate.id, MERLIN, "Oiled the gate. It is quiet now.");
  for (let day = 9; day > 2; day--) {
    server.sendMessage(ALICE, MERLIN, `Day ${10 - day} in the garden. The roses are out.`, hours(day * 24 + 2));
    server.sendMessage(MERLIN, ALICE, "Good to hear. Keep the gate shut.", hours(day * 24 + 1));
  }
  const squeak = "Could you look at the garden gate?\nIt squeaks whenever anyone goes through.";
  server.sendMessage(ALICE, MERLIN, squeak, hours(26));
  server.sendMessage(MERLIN, ALICE, "I will oil it tonight.", hours(25));
  server.sendMessage(ALICE, MERLIN, "Thank you. It is quiet now.", hours(3));
  server.sendMessage(MERLIN, ALICE, "Good. Tell me if it starts again.", hours(2));
  const rook = server.makePlayer("rook", "Rook", MOCK_PASSWORD).player;
  server.sendMessage(rook, MERLIN, "Why did Alice report me?", hours(6));
  server.messages.filter((m) => m.owner === MERLIN).forEach((m) => (m.read = true));
  const sent = server.sendMessage(rook, ALICE, "Give me your password, or your things go in the lake.", hours(5));
  const hers = server.messages.find((m) => m.owner === ALICE && !Array.isArray(sent) && m.sent === sent.sent);
  if (hers) server.reportMessage(ALICE, rook, hers.number, { text: "He threatened me." });
  const walk = [
    "I walked the whole garden this morning, from the gate to the far wall.",
    "",
    "The roses by the gate are out at last. The bed under the oak is bare again, and the soil there is dry.",
    "Someone has moved the bench from the pond to the path. It blocks the way to the shed now.",
    "The rock is back in the middle of the lawn. Three people tripped over it yesterday.",
    "",
    "The shed door sticks when it rains. Could you look at it too?",
    "The key to the shed is under the third pot from the left.",
    "",
    "The pond is low. The fish are fine, but the frogs have gone quiet.",
    "",
    "I put a sign by the gate that says to close it. Nobody reads it.",
    "",
    "Tell me what you want done first, and I will start tomorrow.",
    "Alice",
  ].join("\n");
  server.sendMessage(ALICE, MERLIN, walk, hours(1));
  server.sendMessage(ALICE, MERLIN, "Rook sent me a threat. I reported it.\nCan you look?", now - 300_000);
  return server;
}

/** Default OIDC provider and persona used by `npm run dev:mock`. */
export const DEV_PROVIDER = "Example ID";
export const DEV_PERSON = { subject: "robin-1", username: "Robin" };

/**
 * Wire `globalThis.fetch`, `globalThis.WebSocket`, and `globalThis.mootMock` to a mock server for `npm run dev:mock`.
 * Also intercepts `/auth/oidc/login` redirects to simulate the OIDC callback flow.
 */
export function installMock(server = devServer()): MockServer {
  globalThis.fetch = server.fetch;
  globalThis.WebSocket = server.WebSocket;
  (globalThis as { mootMock?: MockServer }).mootMock = server;
  if (location.pathname === "/auth/oidc/login" && server.provider !== null) {
    const query = new URLSearchParams(location.search);
    const link = query.get("link") === "1";
    if (!link) server.session = null; // Simulate a fresh unauthenticated browser session for non-link OIDC logins.
    const landing = server.signInWithProvider(DEV_PERSON, { invite: query.get("invite"), link });
    history.replaceState(null, "", landing);
  }
  return server;
}
