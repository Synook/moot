// MockConsole: WebSocket session lifecycle, room/examine cards, prompts, and console commands.

import { spells } from "../commands";
import {
  CLOSE_REPLACED,
  ELSEWHERE,
  isRecord,
  partText,
  ungated,
  type ObjId,
  type Part,
  type Ref,
  type Value,
} from "../moot";
import { pronounsLabel, pronounSet, pronounWords } from "../pronouns";
import { MockAccounts } from "./accounts";
import {
  ACCEPT_TERMS,
  commentOnly,
  INBOX_EMPTY,
  MOCK_HELP,
  NO_NEW_MESSAGES,
  NOBODY_TO_REPLY,
  noMessagesWith,
  noPlayerCalled,
  NOT_PROGRAMMER,
  NOT_TO_YOURSELF,
  noSuchMessage,
  PRONOUNS_ARE,
} from "./messages";
import { mockEvaluate } from "./python";
import { MOCK_NESTING, MOCK_WHERE, obj, PLAYER, ROOM, THING } from "./seed";
import { MockSocket } from "./socket";
import {
  joined,
  joinWords,
  listed,
  MOCK_ORDINALS,
  notAChoice,
  told,
  whichText,
  type MockMessage,
  type MockObject,
  type MockPrompt,
  type MockVerb,
} from "./types";

export class MockConsole extends MockAccounts {
  // -- WebSocket lifecycle -----------------------------------------------------

  accept(socket: MockSocket): void {
    if (socket.readyState !== MockSocket.CONNECTING) return;
    const account = this.session;
    if (!account) {
      socket.drop(); // Reject handshake without an active session, matching the gateway.
      return;
    }
    socket.open();
    const me = this.obj(account.player);
    // Identify the page tab and whether it requests a fresh/takeover connection.
    const params = new URL(socket.url, "http://mock").searchParams;
    const page = params.get("page");
    const takes = params.get("fresh") === "1" || params.get("takeover") === "1";
    const held = this.live.size > 0 || this.kept !== null || this.away; // Active in the world (open socket, grace window, or another window).
    if (held && this.holder !== page && !takes) {
      // Reject unrequested reconnects from background tabs while another page holds the player.
      socket.emit({ type: "system", text: ELSEWHERE });
      socket.drop(CLOSE_REPLACED);
      return;
    }
    this.holder = page;
    this.away = false;
    for (const open of [...this.live]) this.replace(open); // Replace any currently open socket.
    this.live.add(socket);
    const kept = this.kept;
    const dropped = this.keptDropped;
    this.kept = null;
    if (takes || !held) {
      socket.emit({ type: "system", text: `Connected as ${me.name} (#${me.id}).` });
      if (this.motd) socket.emit({ type: "system", kind: "motd", text: this.motd });
      // Report unread mail count on fresh connections.
      const unread = this.unreadOf(me.id);
      if (unread > 0) {
        const them = unread === 1 ? "1 new message" : `${unread} new messages`;
        socket.emit({ type: "system", text: `You have ${them}. Type @read to read ${unread === 1 ? "it" : "them"}.` });
        socket.emit({ type: "inbox", unread });
      }
    }
    if (kept !== null || (held && !takes)) {
      // Reconnecting during grace or before the server noticed a disconnect: emit `resumed` and replay buffered events.
      socket.emit({ type: "resumed", missed: kept?.length ?? 0, dropped: kept === null ? 0 : dropped });
      for (const event of kept ?? []) socket.emit(event);
    }
    if (this.gated(account)) socket.emit({ type: "system", kind: "accept_terms", text: ACCEPT_TERMS });
    if (this.asking) socket.emit(this.asking.event); // Re-emit any pending interactive prompt.
    const room = me.location === null ? null : this.obj(me.location);
    const show = held && (takes || (kept !== null && dropped > 0)); // Re-send room context if this page took over or missed dropped events.
    if (this.roomEvents && (show || !held)) socket.emit(this.location(me)); // Emit current location on initial connect or takeover.
    if (show && room) this.showRoom(socket, me, room);
  }

  /** Close a superseded socket with `ELSEWHERE` and code 4004. */
  protected replace(socket: MockSocket): void {
    this.live.delete(socket); // Also clear sockets dropped silently via `vanish()`.
    socket.emit({ type: "system", text: ELSEWHERE });
    socket.drop(CLOSE_REPLACED);
  }

  /**
   * Simulate another browser window taking over the session player: close local sockets with 4004 and assign
   * ownership to `page` until a local socket takes over again.
   */
  elsewhere(page = "elsewhere"): void {
    for (const open of [...this.live]) this.replace(open);
    this.kept = null;
    this.holder = page;
    this.away = true;
  }

  /** Handle socket closure; start presence grace if the session's last open socket dropped unexpectedly. */
  closed(socket: MockSocket, code: number, wasOpen: boolean): void {
    this.live.delete(socket);
    if (!wasOpen || !this.presenceGrace || !this.session || [4000, 4001, 4002, 4004].includes(code)) return;
    if (this.live.size > 0) return;
    this.kept = [];
    this.keptDropped = 0;
  }

  /** Emit a `prompt` event to the session player and register `then` to handle their next line. */
  ask(
    text: string,
    from: ObjId,
    then: (socket: MockSocket, answer: string | null) => void,
    choices?: Ref[],
  ): string {
    const task = `ask-${this.nextAsk++}`;
    const asker = this.objects.get(from);
    const event: MockPrompt = {
      type: "prompt",
      text,
      task,
      from: this.ref(from),
      owner: asker ? this.ref(asker.owner) : null,
      ...(choices ? { choices } : {}),
    };
    this.asking = { event, then, ...(choices ? { which: choices.map((c) => c.id) } : {}) };
    for (const s of this.sockets) s.emit(event);
    return task;
  }

  /**
   * Prompt the session player to disambiguate `words` among `things` (simulating `which()`).
   * Non-answer input cancels the prompt and runs as a normal command; `@abort` cancels it.
   */
  askWhich(words: string, things: ObjId[], from: ObjId, then: (socket: MockSocket, chosen: ObjId) => void): string {
    const offered = things.map((id) => this.ref(id)!);
    return this.ask(whichText(words, offered), from, (socket, answer) => then(socket, Number(answer)), offered);
  }

  /**
   * Parse a disambiguation response against `things` (matching server `read_answer`): 1-based index/ordinal, `#id`,
   * or unique name match. Returns `"refused"` for out-of-range numbers/IDs or `null` for non-answers.
   */
  readAnswer(line: string, things: readonly ObjId[]): ObjId | "refused" | null {
    let words = line.trim().toLowerCase().split(/\s+/).filter(Boolean);
    if (words.length > 1 && ["a", "an", "the"].includes(words[0])) words = words.slice(1);
    const phrase = words.join(" ");
    const nth = /^\d+$/.test(phrase) ? Number(phrase) : MOCK_ORDINALS.indexOf(phrase) + 1 || null;
    if (nth !== null) return things[nth - 1] ?? "refused";
    const numbered = phrase.match(/^#(\d+)$/);
    if (numbered) return things.includes(Number(numbered[1])) ? Number(numbered[1]) : "refused";
    if (!phrase) return null;
    const bare = (name: string) => name.toLowerCase().replace(/^(a|an|the) /, "");
    const said = line.trim().toLowerCase().split(/\s+/).join(" ");
    const named = things.filter((id) => {
      const name = this.objects.get(id)?.name ?? "";
      return name.toLowerCase() === said || bare(name) === phrase;
    });
    const anywhere = () => things.filter((id) => bare(this.objects.get(id)?.name ?? "").includes(phrase));
    const found = named.length > 0 ? named : anywhere();
    return found.length === 1 ? found[0] : null;
  }

  /** Clear the active prompt and notify all sockets with `prompt_end`. */
  endAsking(reason: "answered" | "aborted" | "timeout" | "killed"): void {
    const asked = this.asking;
    if (!asked) return;
    this.asking = null;
    for (const s of this.sockets) s.emit({ type: "prompt_end", task: asked.event.task, reason });
  }

  command(socket: MockSocket, line: string): void {
    const player = this.session ? this.obj(this.session.player) : null;
    if (!player) return;
    const [word, ...rest] = line.trim().split(/\s+/);
    // Group all text events from this command under a single run ID.
    const run = this.nextRun++;
    const reply = (text: string, type = "text") => socket.emit(type === "text" ? { type, text, run } : { type, text });
    const room = player.location === null ? null : this.obj(player.location);
    this.awayMessage = ""; // Any command clears @away status, matching the server.
    if (word === "@away") {
      this.awayMessage = rest.join(" ") || "away";
      const said = rest.length ? `You are away: ${rest.join(" ")}` : "You are away";
      return reply(`${said}. Your next line brings you back.`);
    }
    if (word === "@back") return reply("You are back.");
    if (this.gated(this.session!) && !ungated(line)) {
      socket.emit({ type: "system", kind: "accept_terms", text: ACCEPT_TERMS });
      return;
    }
    if (this.asking?.which) {
      // Handle a pending `which()` prompt; non-answers cancel the prompt and fall through as commands.
      const { then, which } = this.asking;
      const aborted = line.trim().toLowerCase() === "@abort";
      const picked = aborted ? null : this.readAnswer(line, which);
      if (picked === "refused") return reply(notAChoice(line.trim()), "error");
      this.endAsking(aborted ? "aborted" : "answered");
      if (aborted) return;
      if (picked !== null) return then(socket, String(picked));
    } else if (this.asking) {
      // Route the line to the active prompt handler (`@abort` cancels with null).
      const { then } = this.asking;
      const aborted = line.trim().toLowerCase() === "@abort";
      this.endAsking(aborted ? "aborted" : "answered");
      then(socket, aborted ? null : line);
      return;
    }
    // Pending parser disambiguation applies only to the next non-eval line.
    const question = this.question;
    this.question = null;
    if (question && !word.startsWith(";")) {
      const picked = this.readAnswer(line, question.things);
      if (picked === "refused") return reply(`"${line.trim()}" is not one of the choices.`, "error");
      if (picked !== null) return this.command(socket, question.line.replace(question.words, `#${picked}`));
    }
    if (word.startsWith(";")) {
      this.evaluate(socket, player, room, line.trim().replace(/^;+/, "").trim());
      return;
    }
    if (word.toLowerCase() === "help") return reply(MOCK_HELP);
    if (word.toLowerCase() === "@quit") return this.quit();
    if (word === "@recycle" && rest.length > 0 && this.findAll(player, room, rest.join(" ")).length > 1) {
      // Multiple matches trigger `which()` disambiguation, then rerun `@recycle` with the chosen ID.
      const several = this.findAll(player, room, rest.join(" ")).map((t) => t.id);
      this.askWhich(rest.join(" "), several, this.buildingId, (answered, chosen) =>
        this.command(answered, `@recycle #${chosen}`),
      );
      return;
    }
    if (word === "@recycle") {
      const what = rest.join(" ");
      const thing = this.findThing(player, room, what);
      if (!thing) return reply(what ? `I see no "${what}" here.` : "Recycle what?", "error");
      const label = `${thing.name} (#${thing.id})`;
      if (this.accounts.some((a) => a.player === thing.id)) return reply("You can't recycle a player.", "error");
      if (!this.controls(player.id, thing.owner)) {
        return reply(`You can't recycle ${thing.name}. It isn't yours.`, "error");
      }
      // Prompt originates from the building command set, matching the server.
      this.ask(`Recycle ${label} for good? Type yes to recycle it.`, this.buildingId, (answered, answer) => {
        const resumed = this.nextRun++; // Resumed task output uses its own run ID.
        const said = (text: string, type = "text") =>
          answered.emit(type === "text" ? { type, text, run: resumed } : { type, text });
        if (answer?.trim().toLowerCase() !== "yes") return said(`You keep ${label}.`);
        const [status, refused] = this.recycle(player.id, thing.id);
        if (status === 204) said(`You recycle ${label}.`);
        else said((refused as { error: string }).error, "error");
      });
      return;
    }
    if (word === "@create") {
      const name = rest.join(" ");
      if (!name) return reply("Create what? Type @create and a name.", "error");
      const refused = this.overQuota(player.id);
      if (refused) return reply(refused, "error");
      const id = this.nextId++;
      this.objects.set(id, obj({ id, name, parent: THING, owner: player.id, location: player.id }));
      reply(`You create ${name} (#${id}).`);
      this.quotaChanged(player.id);
      return;
    }
    if (word === "@dig") {
      this.digFrom(player, room, rest, reply);
      return;
    }
    if (word === "@pronouns") {
      const words = rest.join(" ");
      if (!words) return reply(`Your pronouns are ${pronounsLabel(this.value(player.id, "pronouns"))}.`);
      const found = pronounWords(words.includes("/") ? words : words.split(/\s+/).join("/"));
      if (!found) return reply(PRONOUNS_ARE, "error");
      const value = pronounSet(found.join("/")) ?? found.join("/");
      player.props.pronouns = { value, owner: player.id, perms: "rc", defines: false };
      return reply(`Your pronouns are ${pronounsLabel(value)} now.`);
    }
    if (this.messageCommand(socket, player.id, word.toLowerCase(), rest, run)) return;
    if (word === "say") {
      const said = rest.join(" ");
      reply(`You say, "${said}"`);
      for (const thing of room ? this.contents(room.id) : []) {
        const replies = this.value(thing.id, "replies");
        if (typeof replies !== "object" || replies === null || Array.isArray(replies)) continue;
        for (const [heard, answer] of Object.entries(replies)) {
          if (heard && said.toLowerCase().includes(heard.toLowerCase())) {
            socket.emit({ type: "text", run, ...told(this.namePart(thing), ` says, "${String(answer)}"`) });
          }
        }
      }
      return;
    }
    if (["take", "get", "drop"].includes(word.toLowerCase()) && rest.length > 0) {
      const words = rest.join(" ");
      const several = /^all\b|,|\band\b/i.test(words) ? [] : this.findAll(player, room, words);
      if (several.length > 1) {
        // Ambiguous match emits an error event with choices for one-turn parser disambiguation.
        this.question = { line, words, things: several.map((t) => t.id) };
        const choices = several.map((t) => ({ id: t.id, name: t.name }));
        socket.emit({ type: "error", text: whichText(words, choices), choices });
        return;
      }
      this.takeOrDrop(player, room, word.toLowerCase() === "drop", words, reply);
      return;
    }
    if (spells("l*ook", word) && room && rest.length === 0) {
      this.showRoom(socket, player, room, undefined, run);
      return;
    }
    const pulled = word === "pull" && rest.length > 0 ? this.findThing(player, room, rest.join(" ")) : undefined;
    const shows = pulled ? this.value(pulled.id, "shows") : undefined;
    const vault = typeof shows === "number" ? this.objects.get(shows) : undefined;
    if (pulled && vault && this.isa(vault.id, ROOM)) {
      // Pulling an object with a `shows` room ID displays that room; attribute the card via `via` when owned by
      // another non-wizard player (matching server `moot.world.server`).
      const owner = this.obj(pulled.owner);
      const via = owner.id !== player.id && !owner.wizard ? [{ id: owner.id, name: owner.name }] : undefined;
      this.showRoom(socket, player, vault, via, run);
      return;
    }
    const far = spells("l*ook", word) && rest.length === 1 ? rest[0].match(/^#(\d+)$/) : null;
    const there = far ? this.objects.get(Number(far[1])) : undefined;
    if (this.roomEvents && there && there.id !== room?.id && this.isa(there.id, ROOM)) {
      // Remote room lookup: show only name and description, matching the server.
      const said = this.textOf(this.value(there.id, "description"));
      if (!this.core25) {
        socket.emit({ type: "text", kind: "room", run, ...this.roomCard(there, [], []) });
        return;
      }
      // Core 25 emits tagged room lines followed by a structured `room` event.
      const description = said.map(partText).join("");
      for (const text of [there.name, ...(description ? description.split("\n") : [])]) {
        socket.emit({ type: "text", kind: "room", run, text });
      }
      socket.emit({ type: "room", id: there.id, name: there.name, description, exits: [], contents: [], players: [] });
      return;
    }
    if (spells("l*ook", word) && rest.length > 0) {
      // Look at a reachable object or any object by `#id`.
      const words = rest.join(" ").replace(/^(at|in|on)\s+/i, "");
      const thing = this.findThing(player, room, words);
      if (!thing) return reply(`I see no "${words}" here.`, "error");
      if (thing.id === room?.id) return this.showRoom(socket, player, room, undefined, run);
      this.named(player.id, thing);
      return this.lookAt(socket, thing, run);
    }
    if (spells("@exam*ine <thing>", word)) {
      const what = rest.join(" ");
      const thing = this.findThing(player, room, what);
      if (thing) {
        this.named(player.id, thing);
        this.examine(socket, thing);
      } else reply(what ? `There is no "${what}" here.` : "Examine what?");
      return;
    }
    const direction = (word === "go" ? rest.join(" ") : rest.length === 0 ? word : "").toLowerCase();
    const exit = room ? this.exits.get(room.id)?.find((e) => e.direction === direction) : undefined;
    if (exit && exit.to !== null) {
      player.location = exit.to;
      if (this.roomEvents) socket.emit(this.location(player)); // Emit location before the room description.
      this.showRoom(socket, player, this.obj(exit.to), undefined, run);
      return;
    }
    if (word === "go") {
      reply("You can't go that way.");
      return;
    }
    const extra = [...this.setsOf(player.id), ...this.featuresOf(player.id)].map((f) => f.id);
    for (const where of [player.id, ...extra, room?.id]) {
      if (where === undefined) continue;
      for (const v of this.verbs(where)) {
        if (this.commandsOf(v.definer, v.name).commands.some((c) => spells(c, word))) {
          this.run(socket, v.definer, v.name, v.verb, run);
          return;
        }
      }
    }
    // Match object-defined commands ending in `<this>` (such as `rub <this>` or `engrave <text...> on <this>`).
    for (let k = 0; k < rest.length; k++) {
      const thing = this.findThing(player, room, rest.slice(k).join(" "));
      for (const v of thing ? this.verbs(thing.id) : []) {
        const fits = this.commandsOf(v.definer, v.name).commands.some((c) => {
          const elements = c.trim().split(/\s+/);
          if (!spells(c, word) || elements.at(-1) !== "<this>") return false;
          const before = elements.length > 2 ? elements[elements.length - 2] : null;
          if (before === null) return k === 0;
          if (/^<.+>$/.test(before)) return k > 0;
          return k > 0 && before.toLowerCase().split("|").includes(rest[k - 1].toLowerCase());
        });
        if (fits) return this.run(socket, v.definer, v.name, v.verb, run);
      }
    }
    reply("I don't understand that.");
  }

  /**
   * Execute `take`/`get`/`drop` supporting `all`, `all from <container>`, and comma/`and`-separated object lists.
   * Reports successful moves before refusals (using error events only if nothing succeeded).
   */
  protected takeOrDrop(
    player: MockObject,
    room: MockObject | null,
    dropping: boolean,
    words: string,
    reply: (text: string, type?: string) => void,
  ): void {
    const isPlayer = (o: MockObject) => this.accounts.some((a) => a.player === o.id) || this.isa(o.id, PLAYER);
    let things: MockObject[] = [];
    const from = words.trim().match(/^all\s+(?:from|in|inside|on)\s+(.+)$/i);
    if (from && !dropping) {
      // Take everything from a visible container.
      const holder = this.findThing(player, room, from[1]);
      if (!holder || !this.showsContents(holder)) return reply(`I see no "${words.trim()}" here.`, "error");
      things = this.contents(holder.id);
      if (things.length === 0) return reply("There is nothing to take.", "error");
    } else if (words.trim().toLowerCase() === "all") {
      const here = room ? this.contents(room.id).filter((o) => !isPlayer(o)) : [];
      things = dropping ? this.contents(player.id) : here;
      if (things.length === 0) return reply(dropping ? "You have nothing to drop." : "There is nothing to take.", "error");
    } else {
      for (const part of words.split(/\s*,\s*|\s+and\s+/i).filter(Boolean)) {
        const found = this.findThing(player, room, part);
        if (!found) return reply(`I see no "${part}" here.`, "error");
        if (!things.includes(found)) things.push(found);
      }
    }
    const refused: string[] = [];
    let done = false;
    for (const thing of things) {
      const mine = thing.location === player.id;
      if (dropping && (!mine || !room)) refused.push(`You don't have ${thing.name}.`);
      else if (!dropping && (isPlayer(thing) || thing.id === room?.id)) refused.push(`You can't take ${thing.name}.`);
      else if (!dropping && mine) refused.push(`You already have ${thing.name}.`);
      else {
        const from = thing.location === room?.id ? null : (this.objects.get(thing.location ?? -1) ?? null);
        thing.location = dropping ? room!.id : player.id;
        if (dropping) reply(`You drop ${thing.name}.`);
        else reply(from ? `You take ${thing.name} from ${from.name}.` : `You take ${thing.name}.`);
        done = true;
      }
    }
    for (const text of refused) reply(text, done ? "text" : "error");
  }

  /**
   * Emit a room description in legacy plain text, core-26 single `kind: "room"` card (`roomCard`), or core-25
   * tagged lines plus a `room` event. Attaches `via` and `run` metadata when provided.
   */
  protected showRoom(socket: MockSocket, player: MockObject, room: MockObject, via?: Ref[], run?: number): void {
    const description = String(this.value(room.id, "description") ?? "");
    // Exclude the viewer and hidden objects, matching Generic Room `get_display_contents`.
    const others = this.contents(room.id).filter((o) => o.id !== player.id && !this.hidden(room, o));
    const isPlayer = (o: MockObject) => this.accounts.some((a) => a.player === o.id);
    const tags = { ...(run === undefined ? {} : { run }), ...(via ? { via } : {}) };
    if (this.roomEvents && !this.core25) {
      const things = others.filter((o) => !isPlayer(o));
      socket.emit({ type: "text", kind: "room", ...tags, ...this.roomCard(room, things, others.filter(isPlayer)) });
      return;
    }
    if (this.roomEvents) {
      // Emit core-25 tagged room lines first (ignored by newer clients), then the structured `room` event.
      const said = this.textOf(this.value(room.id, "description"));
      const words = said.map(partText).join("");
      const marked = said.some((p) => typeof p !== "string");
      const lines: { text: string; parts?: Part[] }[] = [{ text: room.name }];
      if (marked) lines.push(told(...said));
      else if (words) lines.push(...words.split("\n").map((text) => ({ text })));
      const named = (os: MockObject[]) => listed(os.map((o) => this.namePart(o)));
      const things = others.filter((o) => !isPlayer(o));
      const people = others.filter(isPlayer);
      if (things.length > 0) lines.push(told("You see ", ...named(things), " here."));
      if (people.length > 0) lines.push(told(...named(people), people.length === 1 ? " is here." : " are here."));
      for (const line of lines) socket.emit({ type: "text", kind: "room", ...tags, ...line });
      const ref = (o: MockObject) => ({ id: o.id, name: o.name });
      socket.emit({
        type: "room",
        id: room.id,
        name: room.name,
        description: words,
        exits: (this.exits.get(room.id) ?? []).map(({ direction, id }) => ({ direction, id })),
        contents: others.filter((o) => !isPlayer(o)).map(ref),
        players: others.filter(isPlayer).map((o) => ({ ...ref(o), status: this.statusOf(o.id) })),
        ...(via ? { via } : {}),
      });
      return;
    }
    const tagged = via && run !== undefined ? { run, via } : {};
    socket.emit({ type: "text", text: room.name, ...tagged });
    if (description) socket.emit({ type: "text", text: description, ...tagged });
    if (others.length) {
      const names = others.map((o) => this.namePart(o));
      socket.emit({ type: "text", ...told("You see ", ...joined(names, ", "), " here."), ...tagged });
    }
  }

  /**
   * Build a core-26 room card (`{text, parts}`) containing the room name, description, visible things, and players
   * with status/owner metadata attached to inline parts.
   */
  roomCard(
    room: MockObject,
    things: readonly MockObject[],
    people: readonly MockObject[],
  ): { text: string; parts: Part[] } {
    const parts: Part[] = [this.namePart(room)];
    const said = this.textOf(this.value(room.id, "description"));
    if (said.length > 0) parts.push("\n", ...said);
    const named = (os: readonly MockObject[]) => listed(os.map((o) => this.namePart(o)));
    if (things.length > 0) parts.push("\nYou see ", ...named(things), " here.");
    if (people.length > 0) parts.push("\n", ...named(people), people.length === 1 ? " is here." : " are here.");
    const statused = parts.map((p) => {
      if (typeof p === "string" || p.words !== undefined) return p;
      if (p.kind === "player") return { ...p, status: this.statusOf(p.id) };
      const owner = p.kind === "thing" ? this.objects.get(this.obj(p.id).owner) : undefined;
      return owner ? { ...p, owner: { id: owner.id, name: owner.name } } : p;
    });
    return told(...joinWords(statused));
  }

  /** Emit a single rich-text event describing `thing` (plus carried items when `thing` is a player). */
  protected lookAt(socket: MockSocket, thing: MockObject, run: number): void {
    const parts: Part[] = [this.namePart(thing)];
    const description = this.textOf(this.value(thing.id, "description"));
    if (description.map(partText).join("")) parts.push("\n", ...description);
    const held = this.kindOf(thing) === "player" ? this.contents(thing.id).filter((o) => !this.hidden(thing, o)) : [];
    if (held.length > 0) parts.push("\nCarrying:", ...held.flatMap((o) => ["\n  ", this.namePart(o)]));
    socket.emit({ type: "text", run, ...told(...parts) });
  }



  /** Convert a string or `{"__text__": [...]}` value into resolved `Part[]`, formatting missing objects as `#id`. */
  protected textOf(value: Value | undefined): Part[] {
    const kept = isRecord(value) && Array.isArray(value.__text__) ? value.__text__ : null;
    if (!kept) return typeof value === "string" && value ? [value] : [];
    return kept.flatMap((part): Part[] => {
      if (typeof part === "string") return part ? [part] : [];
      const flagged = isRecord(part) && isRecord(part.obj) ? part : null;
      const ref = flagged ? flagged.obj : part;
      const id = isRecord(ref) && typeof ref.__obj__ === "number" ? ref.__obj__ : null;
      const o = id === null ? undefined : this.objects.get(id);
      if (!o) return id === null ? [] : [`#${id}`];
      const named = this.namePart(o);
      if (typeof flagged?.words === "string") return [{ ...named, words: flagged.words }];
      if (flagged?.capital !== true) return [named];
      return [{ ...named, name: named.name.charAt(0).toUpperCase() + named.name.slice(1) }];
    });
  }

  /**
   * Resolve `what` for `player`: `#id`, `me`, `here`, nearby/held objects, or nested container paths
   * (e.g., `note on desk`, split on the last location preposition up to `steps` deep).
   */
  protected findThing(
    player: MockObject,
    room: MockObject | null,
    what: string,
    among?: MockObject[],
    steps = MOCK_NESTING,
  ): MockObject | undefined {
    const word = what.trim().toLowerCase();
    if (!word) return undefined;
    const numbered = word.match(/^#(\d+)$/);
    if (numbered) return this.objects.get(Number(numbered[1]));
    if (word === "me" && !among) return player;
    if (word === "here" && !among) return room ?? undefined;
    const near = among ?? [
      ...(room ? this.contents(room.id) : []),
      ...this.contents(player.id),
      ...(room ? [room] : []),
    ];
    const bare = (name: string) => name.toLowerCase().replace(/^(a|an|the) /, "");
    const found =
      near.find((o) => o.name.toLowerCase() === word || bare(o.name) === word) ??
      near.find((o) => o.name.toLowerCase().includes(word));
    if (found || steps === 0) return found;
    const words = word.split(/\s+/);
    const at = words.findLastIndex((w, i) => i > 0 && i < words.length - 1 && MOCK_WHERE.includes(w));
    if (at < 0) return undefined;
    const holder = this.findThing(player, room, words.slice(at + 1).join(" "), among);
    if (!holder || !this.showsContents(holder)) return undefined;
    return this.findThing(player, room, words.slice(0, at).join(" "), this.contents(holder.id), steps - 1);
  }

  /** Find all nearby/held objects matching `what` (preferring exact or article-stripped matches over substrings). */
  protected findAll(player: MockObject, room: MockObject | null, what: string): MockObject[] {
    const word = what.trim().toLowerCase();
    if (!word || /^#\d+$/.test(word) || word === "me" || word === "here") return [];
    const near = [...(room ? this.contents(room.id) : []), ...this.contents(player.id), ...(room ? [room] : [])];
    const bare = (name: string) => name.toLowerCase().replace(/^(a|an|the) /, "");
    const exact = near.filter((o) => o.name.toLowerCase() === word || bare(o.name) === word);
    return exact.length > 0 ? exact : near.filter((o) => o.name.toLowerCase().includes(word));
  }

  /** Record `thing` as the referent for `player`'s object pronouns (`it`/`them` or the player's object pronoun). */
  protected named(player: ObjId, thing: MockObject): void {
    if (thing.id === player) return;
    const theirs = this.pronouns.get(player) ?? new Map<string, ObjId>();
    this.pronouns.set(player, theirs);
    if (!this.isa(thing.id, PLAYER)) {
      theirs.set("it", thing.id);
      theirs.set("them", thing.id);
      return;
    }
    theirs.set((pronounWords(this.value(thing.id, "pronouns")) ?? ["they", "them"])[1], thing.id);
  }

  /** Return whether non-player object `thing` exposes its contents to nested matching (`shows_contents`). */
  protected showsContents(thing: MockObject): boolean {
    return this.value(thing.id, "shows_contents") === true && !this.isa(thing.id, PLAYER);
  }

  /**
   * Return whether `thing` is hidden from `look` in `place` (`obvious === false` and owned by `place`'s owner or a
   * wizard). Hidden objects are also omitted from tab completion.
   */
  protected hidden(place: MockObject, thing: MockObject): boolean {
    if (this.value(thing.id, "obvious") !== false) return false;
    return thing.owner === place.owner || this.objects.get(thing.owner)?.wizard === true;
  }

  /** Emit `@examine` tagged text lines followed by the structured `examine` card event. */
  protected examine(socket: MockSocket, thing: MockObject): void {
    const parent = this.ref(thing.parent);
    const owner = this.ref(thing.owner);
    const location = this.ref(thing.location);
    const description = this.textOf(this.value(thing.id, "description")).map(partText).join("");
    const commands = this.verbs(thing.id).flatMap((v) => this.commandsOf(v.definer, v.name).commands);
    // Resolve source/destination room refs for exits.
    const end = (name: string) => {
      const value = this.value(thing.id, name);
      return typeof value === "object" && value !== null && "__obj__" in value ? this.ref(Number(value.__obj__)) : null;
    };
    const leads = this.isa(thing.id, this.exitId) ? { from: end("source"), to: end("destination") } : null;
    const facts = `A ${parent?.name ?? "thing of no parent"}, owned by ${owner?.name ?? "nobody"}, in ${location?.name ?? "nowhere"}.`;
    for (const text of [`${thing.name} (#${thing.id})`, facts]) socket.emit({ type: "text", kind: "examine", text });
    // Tag description lines separately as `part: "description"` matching the server.
    for (const text of description ? description.split("\n") : [])
      socket.emit({ type: "text", kind: "examine", part: "description", text });
    if (commands.length) socket.emit({ type: "text", kind: "examine", text: `Commands: ${commands.join(", ")}` });
    socket.emit({
      type: "examine",
      id: thing.id,
      name: thing.name,
      parent,
      owner,
      location,
      leads,
      description,
      fertile: thing.fertile,
      commands,
      pronouns: this.isa(thing.id, PLAYER) ? pronounsLabel(this.value(thing.id, "pronouns")) : null,
    });
  }

  /** Evaluate a `;` Python snippet for programmers/wizards, emitting `=> <value>` or an error/traceback. */
  protected evaluate(socket: MockSocket, player: MockObject, room: MockObject | null, code: string): void {
    if (!this.grantsOf(player.id).some((g) => g === "programmer" || g === "wizard")) {
      socket.emit({ type: "error", text: NOT_PROGRAMMER });
      return;
    }
    // Reject single-line `#N...` inputs that Python would treat as comments.
    const comment = code.includes("\n") ? null : /^#(\d{1,18})/.exec(code);
    if (comment) {
      socket.emit({ type: "error", text: commentOnly(Number(comment[1])) });
      return;
    }
    const value = mockEvaluate(code, { player, room });
    if ("value" in value) {
      socket.emit({ type: "text", text: `=> ${value.value}` });
      // Notify clients that the room may have changed.
      if (room) this.objectChanged(room.id);
    } else if (value.syntax) socket.emit({ type: "error", text: value.error });
    else {
      const text = ["Traceback (most recent call last):", '  File "<eval>", line 1, in eval', value.error].join("\n");
      socket.emit({ type: "error", text });
    }
  }

  /** Execute mock verb source by interpreting `inherited()`, `player.tell(...)`, and `raise ...` lines. */
  protected run(socket: MockSocket, definer: ObjId, name: string, v: MockVerb, run: number): void {
    const lines = v.source.split("\n");
    for (let i = 0; i < lines.length; i++) {
      if (/^\s*(return )?inherited\(/.test(lines[i])) {
        // Delegate `inherited()` to the nearest ancestor defining the same verb.
        const parent = this.obj(definer).parent;
        const above = parent === null ? undefined : this.verbs(parent).find((found) => found.name === name);
        if (above) this.run(socket, above.definer, name, above.verb, run);
        continue;
      }
      const tell = lines[i].match(/player\.tell\((["'])(.*)\1\)/);
      if (tell) socket.emit({ type: "text", text: tell[2], run });
      const raised = lines[i].match(/^\s*raise (\w+)\((["'])(.*)\2\)/);
      if (raised) {
        // Format raised errors as a single traceback event with source location metadata.
        const text = [
          "Traceback (most recent call last):",
          `  File "#${definer}.${name}", line ${i + 1}, in ${name}`,
          `${raised[1]}: ${raised[3]}`,
        ].join("\n");
        socket.emit({ type: "error", text, object: definer, verb: name, line: i + 1 });
        return;
      }
    }
  }

  /** Handle core mail and moderation console commands (`@inbox`, `@read`, `@send`, `@reply`, `@delete`, `@report`, `@gag`). */
  protected messageCommand(socket: MockSocket, viewer: ObjId, word: string, rest: string[], run: number): boolean {
    const say = (event: object) => socket.emit({ run, ...event });
    const refuse = (text: string) => socket.emit({ type: "error", text });
    const words = rest.join(" ");
    if (word === "@inbox" || word === "@mail") {
      const others = new Map<ObjId, MockMessage[]>();
      for (const m of this.messages.filter((m) => m.owner === viewer).sort((a, b) => a.number - b.number)) {
        const other = m.sender === viewer ? m.recipient : m.sender;
        others.set(other, [...(others.get(other) ?? []), m]);
      }
      if (others.size === 0) return (say({ type: "text", text: INBOX_EMPTY }), true);
      const conversations = [...others]
        .map(([other, held]) => ({ other, held, latest: held[held.length - 1] }))
        .sort((a, b) => b.latest.number - a.latest.number)
        .map(({ other, held, latest }) => ({
          with: this.partyPart(other),
          unread: held.filter((m) => m.recipient === viewer && !m.read).length,
          latest: {
            from: latest.sender === viewer ? "me" : "them",
            sent_at: latest.sent / 1000,
            text: MockAccounts.latestLine(latest.text),
          },
        }));
      const text = conversations.map((c) => `${c.with.name}, ${c.unread} new: ${c.latest.text}`).join("\n");
      say({ type: "text", kind: "inbox", text, card: { conversations } });
      return true;
    }
    if (word === "@read") {
      const at = rest.findIndex((w) => w.toLowerCase() === "before");
      const named = at >= 0 ? rest.slice(0, at).join(" ") : words;
      const before = at >= 0 ? Number(rest[at + 1]) : undefined;
      if (!named) {
        const fresh = this.messages
          .filter((m) => m.owner === viewer && m.recipient === viewer && !m.read)
          .sort((a, b) => a.number - b.number)
          .slice(0, 20);
        const held = this.messages.some((m) => m.owner === viewer);
        if (fresh.length === 0) return (say({ type: "text", text: held ? NO_NEW_MESSAGES : INBOX_EMPTY }), true);
        const messages = fresh.map((m) => this.letter(viewer, m, m.sender));
        const text = messages.map((m) => `${m.number}. ${m.text.split("\n").join(" ")}`).join("\n");
        say({ type: "text", kind: "letters", text, card: { with: null, messages, earlier: false } });
        this.inboxChanged(viewer);
        return true;
      }
      const other = this.playerNamed(viewer, named);
      if (other === null) return (refuse(noPlayerCalled(named)), true);
      const held = this.conversationOf(viewer, other);
      let shown: MockMessage[];
      if (before !== undefined && Number.isInteger(before)) shown = held.filter((m) => m.number < before).slice(-20);
      else {
        const first = held.findIndex((m) => m.recipient === viewer && !m.read);
        shown = first >= 0 ? held.slice(first, first + 20) : held.slice(-20);
      }
      const name = this.objects.get(other)?.name ?? `#${other}`;
      if (shown.length === 0) return (refuse(noMessagesWith(name, before)), true);
      const earlier = held.some((m) => m.number < shown[0].number);
      const messages = shown.map((m) => this.letter(viewer, m));
      const text = messages.map((m) => `${m.number}. ${m.text.split("\n").join(" ")}`).join("\n");
      say({ type: "text", kind: "letters", text, card: { with: this.partyPart(other), messages, earlier } });
      this.inboxChanged(viewer);
      return true;
    }
    if (word === "@send" || word === "@reply") {
      let to: ObjId | null;
      let text: string;
      if (word === "@reply") {
        const latest = this.messages
          .filter((m) => m.owner === viewer && m.recipient === viewer)
          .sort((a, b) => b.number - a.number)[0];
        if (!latest) return (refuse(NOBODY_TO_REPLY), true);
        to = latest.sender;
        text = words;
      } else {
        // Match the longest prefix naming a player before `<text...>`, matching server slot parsing.
        let take = rest.length;
        to = null;
        for (; take > 0; take--) {
          to = this.playerNamed(viewer, rest.slice(0, take).join(" "));
          if (to !== null) break;
        }
        if (to === null) return (refuse(noPlayerCalled(rest[0] ?? "")), true);
        text = rest.slice(take).join(" ");
      }
      if (!text) {
        // Emit an interactive compose card when no message text is provided.
        if (to === viewer) return (refuse(NOT_TO_YOURSELF), true);
        const part = this.partyPart(to);
        const said =
          word === "@send"
            ? told("Type your message after the name: @send ", part, " <text...>")
            : told("Your reply goes to ", part, ". Type @reply and your message.");
        say({ type: "text", kind: "compose", ...said, card: { to: part } });
        return true;
      }
      const sent = this.sendMessage(viewer, to, text);
      if (Array.isArray(sent)) return (refuse(sent[1]), true);
      for (const line of this.sentLines(to, sent.text, run)) socket.emit(line);
      return true;
    }
    const numbered = words.match(/^message\s+(\d+)(?:\s+(.*))?$/i);
    if (word === "@delete" && numbered) {
      const n = Number(numbered[1]);
      const found = this.messages.find((m) => m.owner === viewer && m.number === n);
      if (!found) return (refuse(noSuchMessage(n)), true);
      this.messages = this.messages.filter((m) => m !== found);
      if (found.recipient === viewer && !found.read) this.inboxChanged(viewer);
      say({ type: "text", text: `You delete message ${n}.` });
      return true;
    }
    if (word === "@report" && numbered) {
      const n = Number(numbered[1]);
      const found = this.messages.find((m) => m.owner === viewer && m.number === n);
      if (!found) return (refuse(noSuchMessage(n)), true);
      const [status, answer] = this.reportMessage(viewer, found.sender, n, { text: numbered[2] ?? "" });
      if (status !== 201) return (refuse((answer as { error: string }).error), true);
      say({ type: "text", text: `Your report of message ${n} is recorded for the admins.` });
      return true;
    }
    if (word === "@gag" && words) {
      const who = this.playerNamed(viewer, words);
      if (who === null) return (refuse(noPlayerCalled(words)), true);
      const part = this.namePart(this.obj(who));
      say({ type: "text", ...told("You gag ", part, ". You hear nothing more from them until you @ungag them.") });
      return true;
    }
    return false;
  }
}
