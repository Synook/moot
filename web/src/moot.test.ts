import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ALICE,
  CHATTERBOX,
  FIRST_ROOM,
  INVITE_SPENT,
  MERLIN,
  MOCK_INVITE,
  MOCK_WORLD,
  MockServer,
  MockSocket,
  objectsLabel,
  PET,
  QUIT,
  ROCK,
  ROOM,
} from "./mock/server";
import {
  agoLabel,
  builtinsOf,
  api,
  ApiError,
  BOOTED,
  CLOSE_BOOTED,
  DISCONNECTED_AFTER,
  CLOSE_LEAVING,
  CLOSE_LOGGED_OUT,
  CLOSE_REPLACED,
  cardPart,
  coreChangesOf,
  countLabel,
  ELSEWHERE,
  englishList,
  fetchGuide,
  fetchGuideIndex,
  inboxCard,
  inviteLink,
  isObjValue,
  lettersCard,
  NetworkError,
  noSuchRoute,
  objValue,
  PAGE,
  parseEvent,
  reportsOf,
  severity,
  syntaxErrorLine,
  thingsInReach,
  ungated,
  untilLabel,
  unreachable,
  verbsByName,
  versionLabel,
  WorldSocket,
  type Status,
  type WorldSocketOptions,
  type VerbInfo,
  type WorldEvent,
} from "./moot";
import { mockServer, sent, withoutRoutes } from "./test/helpers";

describe("parseEvent", () => {
  it("takes text, system and error events", () => {
    expect(parseEvent('{"type": "text", "text": "The First Room"}')).toEqual({ type: "text", text: "The First Room" });
    expect(parseEvent('{"type": "system", "text": "Connected."}')).toEqual({ type: "system", text: "Connected." });
    expect(parseEvent('{"type": "error", "text": "Traceback"}')).toEqual({ type: "error", text: "Traceback" });
    expect(parseEvent('{"type": "whatever", "text": "x"}')).toEqual({ type: "text", text: "x" });
  });

  it("keeps the run a text event came in, a whole number, and no other event's", () => {
    expect(parseEvent('{"type": "text", "text": "tick", "run": 17}')).toEqual({ type: "text", text: "tick", run: 17 });
    expect(parseEvent({ type: "text", text: "tick", run: 0 })).toEqual({ type: "text", text: "tick", run: 0 });
    for (const run of [-1, 1.5, "17", null, true, Number.MAX_SAFE_INTEGER + 1]) {
      expect(parseEvent({ type: "text", text: "tick", run })).toEqual({ type: "text", text: "tick" });
    }
    // System events and unknown event types that fall back to text do not carry a run ID.
    expect(parseEvent({ type: "system", text: "Connected.", run: 17 })).toEqual({ type: "system", text: "Connected." });
    expect(parseEvent({ type: "whatever", text: "x", run: 17 })).toEqual({ type: "text", text: "x" });
  });

  it("keeps whose code sent a text event of a run, as a list of objects, and no other event's", () => {
    const via = [{ id: 24, name: "vex" }];
    expect(parseEvent({ type: "text", text: "maple pages you: hi", run: 17, via })).toEqual({
      type: "text",
      text: "maple pages you: hi",
      run: 17,
      via,
    });
    // Preserves multiple `via` entries in server order (innermost/nearest first).
    const both = [
      { id: 38, name: "juniper" },
      { id: 22, name: "rook" },
    ];
    expect(parseEvent({ type: "text", text: "Pepper purrs.", run: 17, via: both })).toEqual({
      type: "text",
      text: "Pepper purrs.",
      run: 17,
      via: both,
    });
    // Drops invalid entries; normalizes legacy single-object `via` into a one-element array.
    expect(parseEvent({ type: "text", text: "hi", run: 17, via: [24, ...both, { id: 9 }] })).toEqual({
      type: "text",
      text: "hi",
      run: 17,
      via: both,
    });
    expect(parseEvent({ type: "text", text: "hi", run: 17, via: via[0] })).toEqual({
      type: "text",
      text: "hi",
      run: 17,
      via,
    });
    // Ignores malformed `via`, text events without a `run`, and system events.
    for (const bad of [24, "vex", { id: "x", name: "vex" }, { id: 24 }, null, [], [24, "vex"]]) {
      expect(parseEvent({ type: "text", text: "hi", run: 17, via: bad })).toEqual({ type: "text", text: "hi", run: 17 });
    }
    expect(parseEvent({ type: "text", text: "hi", via })).toEqual({ type: "text", text: "hi" });
    expect(parseEvent({ type: "system", text: "hi", run: 17, via })).toEqual({ type: "system", text: "hi" });
  });

  it("keeps whose code raised what an error says fail() said, but no run, and no via that is no object", () => {
    const via = [
      { id: 22, name: "rook" },
      { id: 38, name: "juniper" },
    ];
    expect(parseEvent({ type: "error", text: "The world: re-enter your password.", run: 17, via })).toEqual({
      type: "error",
      text: "The world: re-enter your password.",
      via,
    });
    expect(parseEvent({ type: "error", text: "x", object: 6, verb: "fumble", line: 2, via })).toEqual({
      type: "error",
      text: "x",
      source: { object: 6, verb: "fumble", line: 2 },
      via,
    });
    // Disambiguation errors also retain `via`.
    const choices = [
      { id: 12, name: "a brass key" },
      { id: 13, name: "a small silver key" },
    ];
    const asks = { type: "error", text: 'Which "key" do you mean?', choices, via };
    expect(parseEvent(asks)).toEqual(asks);
    for (const bad of [24, "vex", { id: 24 }, null, []]) {
      expect(parseEvent({ type: "error", text: "hi", via: bad })).toEqual({ type: "error", text: "hi" });
    }
  });

  // Sample structured `Part` entries: plain thing, custom-word link, and player.
  const sly = { id: 23, name: "a sly bug", kind: "thing" };
  const lamp = { id: 31, name: "brass lamp", kind: "thing", words: "A brass lamp" };
  const ann = { id: 21, name: "Ann", kind: "player" };
  const parts = ["You see ", sly, " here. ", lamp, " hangs over ", ann, "."];
  const text = "You see a sly bug here. A brass lamp hangs over Ann.";

  it("reads the parts of a text event, of a run or none, and of an error", () => {
    const via = [{ id: 24, name: "vex" }];
    expect(parseEvent({ type: "text", run: 7, via, text, parts })).toEqual({ type: "text", text, run: 7, via, parts });
    expect(parseEvent({ type: "text", text, parts })).toEqual({ type: "text", text, parts });
    expect(parseEvent({ type: "error", text, parts, via })).toEqual({ type: "error", text, via, parts });
    // Source-linked and disambiguation errors also retain `parts`.
    const linked = parseEvent({ type: "error", text, parts, object: 6, verb: "fumble", line: 2 });
    expect(linked).toEqual({ type: "error", text, parts, source: { object: 6, verb: "fumble", line: 2 } });
    const choices = [sly, { id: 24, name: "a sly bug" }].map(({ id, name }) => ({ id, name }));
    expect(parseEvent({ type: "error", text, parts, choices })).toEqual({ type: "error", text, parts, choices });
    // Accepts `{"__obj__": n}` IDs, treats `words: null` as omitted, and drops empty strings.
    const named = { ...lamp, words: null, name: "A brass lamp" };
    const odd = ["You see ", { ...sly, id: { __obj__: 23 } }, "", " here. ", named];
    expect(parseEvent({ type: "text", text: "You see a sly bug here. A brass lamp", parts: odd })).toMatchObject({
      parts: ["You see ", sly, " here. ", { id: 31, name: "A brass lamp", kind: "thing" }],
    });
  });

  it("draws from the text alone a line whose parts do not hold together", () => {
    const plain = { type: "text", text, run: 7 };
    for (const bad of [
      undefined,
      null,
      "You see a sly bug here.",
      [],
      ["You see a sly bug here. A brass lamp hangs over Ann."], // No object parts.
      [...parts.slice(0, -1), 7], // Non-string, non-object part.
      parts.map((p) => (p === sly ? { ...sly, kind: "monster" } : p)), // Unknown kind.
      parts.map((p) => (p === sly ? { ...sly, kind: undefined } : p)),
      parts.map((p) => (p === sly ? { ...sly, id: "23" } : p)), // Non-numeric ID.
      parts.map((p) => (p === sly ? { ...sly, name: 23 } : p)),
      parts.map((p) => (p === lamp ? { ...lamp, words: 5 } : p)), // Non-string words.
      parts.map((p) => (p === lamp ? { ...lamp, words: "" } : p)), // Empty link words.
      parts.map((p) => (p === sly ? { ...sly, name: "" } : p)), // Empty name.
      parts.map((p) => (p === ann ? { ...ann, name: "Bob" } : p)), // Joined text mismatches `text`.
      parts.slice(1),
      [...parts, " "],
    ]) {
      expect(parseEvent({ ...plain, parts: bad })).toEqual({ type: "text", text, run: 7 });
      expect(parseEvent({ type: "error", text, parts: bad })).toEqual({ type: "error", text });
    }
    // Only text and error events accept `parts`.
    expect(parseEvent({ type: "system", text, parts })).toEqual({ type: "system", text });
    expect(parseEvent({ type: "room", id: 6, name: "Hall", parts })).not.toHaveProperty("parts");
  });

  it("keeps whose code showed a room's card, and no via that is no object", () => {
    const via = [{ id: 24, name: "vex" }];
    const room = { id: 31, name: "The Vault", description: "Safe.", exits: [], contents: [], players: [] };
    expect(parseEvent({ type: "room", ...room, via })).toEqual({ type: "room", room, via });
    expect(parseEvent({ type: "room", ...room })).toEqual({ type: "room", room });
    for (const bad of [24, "vex", { id: 24 }, null, []]) {
      expect(parseEvent({ type: "room", ...room, via: bad })).toEqual({ type: "room", room });
    }
  });

  it("takes a resumed event, how many were missed and dropped as whole numbers", () => {
    expect(parseEvent('{"type": "resumed", "missed": 3, "dropped": 0}')).toEqual({
      type: "resumed",
      missed: 3,
      dropped: 0,
    });
    expect(parseEvent({ type: "resumed", missed: -1, dropped: "lots" })).toEqual({
      type: "resumed",
      missed: 0,
      dropped: 0,
    });
    expect(parseEvent({ type: "resumed", missed: 1.5 })).toEqual({ type: "resumed", missed: 0, dropped: 0 });
  });

  it("keeps where an error came from", () => {
    const line = '  File "#6.fumble", line 4, in fumble';
    expect(parseEvent(JSON.stringify({ type: "error", text: line, object: 6, verb: "fumble", line: 4 }))).toEqual({
      type: "error",
      text: line,
      source: { object: 6, verb: "fumble", line: 4 },
    });
    expect(parseEvent({ type: "error", text: "x", object: { __obj__: 6 }, verb: "fumble", line: 2 })).toMatchObject({
      source: { object: 6 },
    });
    // Errors without a line number (e.g. failed before execution) still preserve object and verb.
    expect(parseEvent({ type: "error", text: "x", object: 6, verb: "fumble", line: null })).toEqual({
      type: "error",
      text: "x",
      source: { object: 6, verb: "fumble" },
    });
    expect(parseEvent({ type: "error", text: "x", line: 3 })).toEqual({ type: "error", text: "x" });
  });

  it("drops what is not an event", () => {
    expect(parseEvent("not json")).toBeNull();
    expect(parseEvent('["text", "x"]')).toBeNull();
    expect(parseEvent('{"type": "text"}')).toBeNull();
  });

  it("takes a room, as parts", () => {
    const room = {
      type: "room",
      id: 6,
      name: "The First Room",
      description: "A bare room.",
      exits: [
        { direction: "north", id: 12 },
        { direction: " south ", id: { __obj__: 13 } },
      ],
      contents: [{ id: 7, name: "a grey rock" }],
      players: [{ id: { __obj__: 2 }, name: "Merlin" }],
    };
    expect(parseEvent(JSON.stringify(room))).toEqual({
      type: "room",
      room: {
        id: 6,
        name: "The First Room",
        description: "A bare room.",
        exits: [
          { direction: "north", id: 12 },
          { direction: "south", id: 13 },
        ],
        contents: [{ id: 7, name: "a grey rock" }],
        players: [{ id: 2, name: "Merlin" }],
      },
    });
    // Missing optional fields default to empty; malformed entries are dropped; `name` is required.
    expect(parseEvent({ type: "room", name: "Nowhere" })).toEqual({
      type: "room",
      room: { id: null, name: "Nowhere", description: "", exits: [], contents: [], players: [] },
    });
    expect(
      parseEvent({
        type: "room",
        name: "Odd",
        exits: [{ direction: "" }, "west", { direction: "up" }],
        contents: [{ id: 7 }, { name: "x" }, null],
        players: "everyone",
      }),
    ).toEqual({
      type: "room",
      room: {
        id: null,
        name: "Odd",
        description: "",
        exits: [{ direction: "up", id: null }],
        contents: [],
        players: [],
      },
    });
    expect(parseEvent({ type: "room", text: "The First Room" })).toBeNull();
  });

  it("takes an examine event, as parts", () => {
    const thing = {
      type: "examine",
      id: 12,
      name: "Polly",
      parent: { id: 9, name: "Generic Chatterbox" },
      owner: { id: 8, name: "Alice" },
      location: { id: 6, name: "The First Room" },
      description: "A parrot.",
      fertile: true,
      commands: ["pet <this>", "feed <this> with <thing>"],
    };
    expect(parseEvent(JSON.stringify(thing))).toEqual({
      type: "examine",
      examine: {
        id: 12,
        name: "Polly",
        parent: { id: 9, name: "Generic Chatterbox" },
        owner: { id: 8, name: "Alice" },
        location: { id: 6, name: "The First Room" },
        leads: null,
        description: "A parrot.",
        fertile: true,
        commands: ["pet <this>", "feed <this> with <thing>"],
        pronouns: null,
      },
    });
    // Exit endpoints (`leads.from` and `leads.to`): invalid refs default to null.
    const north = { ...thing, id: 14, name: "north", location: null, leads: { from: { id: 6, name: "The First Room" } } };
    expect(parseEvent(north)).toMatchObject({
      examine: { location: null, leads: { from: { id: 6, name: "The First Room" }, to: null } },
    });
    expect(parseEvent({ ...north, leads: "north" })).toMatchObject({ examine: { leads: null } });
    // Player pronouns string (non-strings default to null).
    const alice = { ...thing, id: 8, name: "Alice", pronouns: "ze/zir/zir/zirs/zirself" };
    expect(parseEvent(alice)).toMatchObject({ examine: { pronouns: "ze/zir/zir/zirs/zirself" } });
    expect(parseEvent({ ...alice, pronouns: 3 })).toMatchObject({ examine: { pronouns: null } });
    // Missing optional fields default to empty; malformed refs/commands are dropped; `id` and `name` are required.
    expect(
      parseEvent({ type: "examine", id: { __obj__: 12 }, name: "Polly", parent: { id: "9" }, commands: [3, "", "go"] }),
    ).toEqual({
      type: "examine",
      examine: {
        id: 12,
        name: "Polly",
        parent: null,
        owner: null,
        location: null,
        leads: null,
        description: "",
        fertile: false,
        commands: ["go"],
        pronouns: null,
      },
    });
    expect(parseEvent({ type: "examine", name: "Polly" })).toBeNull();
    expect(parseEvent({ type: "examine", id: 12 })).toBeNull();
  });

  it("keeps where an error came from when it says more, as from a task", () => {
    const event = { type: "error", text: "x", object: { id: 6, name: "The First Room" }, verb: "tick", line: 2 };
    expect(parseEvent({ ...event, task: 21, kind: "schedule", owner: { id: 2, name: "Merlin" } })).toEqual({
      type: "error",
      text: "x",
      source: { object: 6, verb: "tick", line: 2 },
    });
  });

  it("parses a question a verb asks, and its end", () => {
    const sphinx = { id: 12, name: "a sphinx" };
    const bob = { id: 13, name: "Bob" };
    expect(parseEvent({ type: "prompt", text: "Well?", task: "a-b", from: sphinx, owner: bob })).toEqual({
      type: "prompt",
      prompt: { text: "Well?", task: "a-b", from: sphinx, owner: bob },
    });
    // Non-object `from`/`owner` normalize to null; `text` and `task` are required.
    expect(parseEvent({ type: "prompt", text: "Well?", task: 7, from: "#12" })).toEqual({
      type: "prompt",
      prompt: { text: "Well?", task: "7", from: null, owner: null },
    });
    expect(parseEvent({ type: "prompt", task: "a-b" })).toBeNull();
    expect(parseEvent({ type: "prompt", text: "Well?" })).toBeNull();
    for (const reason of ["answered", "aborted", "timeout", "killed"]) {
      expect(parseEvent({ type: "prompt_end", task: "a-b", reason })).toEqual({ type: "prompt_end", task: "a-b", reason });
    }
    expect(parseEvent({ type: "prompt_end", task: "a-b", reason: "bored" })).toEqual({
      type: "prompt_end",
      task: "a-b",
      reason: "answered",
    });
    expect(parseEvent({ type: "prompt_end" })).toBeNull();
  });

  it("takes the server's refusal of a line until the terms are accepted, and knows the lines it takes", () => {
    const text = "The terms have changed: read and accept them to go on.";
    expect(parseEvent({ type: "system", kind: "accept_terms", text })).toEqual({ type: "accept_terms", text });
    expect(parseEvent({ type: "system", kind: "accept_terms" })).toBeNull();
    for (const line of ["@quit", "@abort", "help", "help @dig", "  HELP  ", "@Abort now"]) expect(ungated(line)).toBe(true);
    for (const line of ["look", "@quitting", "helpful", "say help", "", ";help"]) expect(ungated(line)).toBe(false);
  });

  it("takes what the player has of their quotas, as /api/me says it, checked", () => {
    const quota = {
      objects: { used: 3, limit: 100 },
      tasks: { used: 0, limit: 25 },
      schedules: { used: 1, limit: 10 },
    };
    expect(parseEvent(JSON.stringify({ type: "quota", quota }))).toEqual({ type: "quota", quota });
    // `limit: null` indicates unlimited; `schedules` is optional for older servers.
    const wizard = { objects: { used: 40, limit: null }, tasks: { used: 2, limit: 25 } };
    expect(parseEvent({ type: "quota", quota: wizard })).toEqual({ type: "quota", quota: wizard });
    // Malformed `schedules` is dropped; malformed `objects` or `tasks` rejects the event.
    expect(parseEvent({ type: "quota", quota: { ...wizard, schedules: { used: "1" } } })).toEqual({
      type: "quota",
      quota: wizard,
    });
    for (const objects of [undefined, null, 3, { used: -1, limit: 5 }, { used: 1.5, limit: 5 }, { used: 1 }]) {
      expect(parseEvent({ type: "quota", quota: { ...wizard, objects } })).toBeNull();
    }
    expect(parseEvent({ type: "quota", quota: { ...wizard, tasks: { used: 2, limit: "25" } } })).toBeNull();
    expect(parseEvent({ type: "quota" })).toBeNull();
    // Quota events never fall back to transcript text.
    expect(parseEvent({ type: "quota", text: "3 of 100 objects" })).toBeNull();
  });

  it("takes a location event, where the player is, its ways out and who is there, as a room event lists them", () => {
    const told = {
      type: "location",
      id: 6,
      name: "The First Room",
      exits: [
        { direction: "north", id: 7 },
        { direction: "left", id: null }, // Virtual direction without a backing exit object.
      ],
      players: [{ id: 2, name: "Merlin", status: "idle" }],
    };
    expect(parseEvent(JSON.stringify(told))).toEqual({
      type: "location",
      location: {
        id: 6,
        name: "The First Room",
        exits: [
          { direction: "north", id: 7 },
          { direction: "left", id: null },
        ],
        players: [{ id: 2, name: "Merlin", status: "idle" }],
      },
    });
    // Blank directions, invalid player refs, and unknown statuses are filtered out; `{"__obj__": n}` IDs are accepted.
    expect(
      parseEvent({
        type: "location",
        id: { __obj__: 6 },
        name: "The First Room",
        exits: [{ direction: "  ", id: 7 }, { id: 8 }, { direction: " up ", id: 9 }, 3],
        players: [{ id: 2, name: "Merlin", status: "dozing" }, "Bob"],
      }),
    ).toEqual({
      type: "location",
      location: { id: 6, name: "The First Room", exits: [{ direction: "up", id: 9 }], players: [{ id: 2, name: "Merlin" }] },
    });
    // `id: null` represents nowhere.
    expect(parseEvent({ type: "location", id: null })).toEqual({
      type: "location",
      location: { id: null, name: "", exits: [], players: [] },
    });
    // Legacy pre-core-8 `exits` events are ignored.
    expect(parseEvent({ type: "exits", id: 6, exits: [{ direction: "north", id: 7 }] })).toBeNull();
  });

  it("takes a changed event, an object a task changed, by its number", () => {
    expect(parseEvent(JSON.stringify({ type: "changed", id: 11 }))).toEqual({ type: "changed", id: 11 });
    expect(parseEvent({ type: "changed", id: { __obj__: 11 } })).toEqual({ type: "changed", id: 11 });
    expect(parseEvent({ type: "changed" })).toBeNull();
    expect(parseEvent({ type: "changed", id: "11" })).toBeNull();
  });

  it("takes a reports event, how many reports wait, as a whole number", () => {
    expect(parseEvent(JSON.stringify({ type: "reports", open: 2 }))).toEqual({ type: "reports", open: 2 });
    expect(parseEvent({ type: "reports", open: 0 })).toEqual({ type: "reports", open: 0 });
    for (const open of [undefined, -1, 1.5, "2", null]) expect(parseEvent({ type: "reports", open })).toBeNull();
    // Never falls back to transcript text, even if `text` is present.
    expect(parseEvent({ type: "reports", open: 1, text: "1 report waits." })).toEqual({ type: "reports", open: 1 });
  });

  it("takes an inbox event, how many new messages there are, as a whole number, and nothing else of it", () => {
    expect(parseEvent(JSON.stringify({ type: "inbox", unread: 3 }))).toEqual({ type: "inbox", unread: 3 });
    expect(parseEvent({ type: "inbox", unread: 0 })).toEqual({ type: "inbox", unread: 0 });
    for (const unread of [undefined, -1, 1.5, "3", null, true]) {
      expect(parseEvent({ type: "inbox", unread })).toBeNull();
    }
    // Never leaks message text into the transcript.
    expect(parseEvent({ type: "inbox", unread: 1, text: "Bob sends you a message: hi" })).toEqual({
      type: "inbox",
      unread: 1,
    });
  });

  it("leaves object references in text as text", () => {
    expect(parseEvent({ type: "text", text: 'Polly (#11) says, "{"__obj__": 7}"', object: 11 })).toEqual({
      type: "text",
      text: 'Polly (#11) says, "{"__obj__": 7}"',
    });
  });
});

describe("the inbox's cards", () => {
  const lark = { id: 22, name: "lark", kind: "player", status: "online" } as const;
  const gone = { id: 23, name: "Ann (former player)", kind: "thing" } as const;
  const latest = { from: "them", sent_at: 1_794_526_806.6, text: "one line" };
  const message = { number: 12, from: "them", sent_at: 1_794_526_806.6, text: "words,\nline breaks kept", new: true };
  /** Builds a server inbox card event payload. */
  const event = (kind: string, card: unknown) => ({ type: "text", kind, text: "the card as lines", parts: [], card });

  it("takes a name a card gives, a player's with their status, and nothing that is not one", () => {
    expect(cardPart(lark)).toEqual(lark);
    expect(cardPart({ ...lark, status: "dancing" })).toEqual({ id: 22, name: "lark", kind: "player" });
    expect(cardPart({ ...gone, status: "online" })).toEqual(gone); // Only player parts keep `status`.
    for (const bad of [null, "lark", { ...lark, id: "22" }, { ...lark, name: "" }, { ...lark, kind: "ghost" }])
      expect(cardPart(bad)).toBeNull();
  });

  it("parses @inbox's card, newest first as it came, a gone player as the world names them", () => {
    const card = {
      conversations: [
        { with: lark, unread: 2, latest },
        { with: gone, unread: 0, latest },
      ],
    };
    expect(parseEvent(event("inbox", card))).toEqual({ type: "inbox-card", text: "the card as lines", card });
    expect(inboxCard({ conversations: [] })).toEqual({ conversations: [] });
    // Malformed cards fall back to plain text lines.
    for (const bad of [
      { conversations: "none" },
      { conversations: [{ with: lark, unread: -1, latest }] },
      { conversations: [{ with: lark, unread: 1, latest: { ...latest, from: "someone" } }] },
      { conversations: [{ with: { id: 22 }, unread: 1, latest }] },
    ]) {
      expect(inboxCard(bad)).toBeNull();
      expect(parseEvent(event("inbox", bad))).toEqual({ type: "text", text: "the card as lines" });
    }
  });

  it("parses a card as the server sends it, in its command's run, its plain lines' players with their status", () => {
    const merlin = { id: 2, name: "Merlin", kind: "player", status: "idle" };
    const card = { with: merlin, messages: [message], earlier: false };
    const parts = ["Your messages with ", merlin, ":"];
    const sent = { type: "text", kind: "letters", run: 11, text: "Your messages with Merlin:", parts, card };
    expect(parseEvent(sent)).toEqual({ type: "letters", text: "Your messages with Merlin:", card });
    // Malformed card falls back to plain text with `run`, stripping player status from `parts`.
    expect(parseEvent({ ...sent, card: { with: merlin } })).toEqual({
      type: "text",
      text: "Your messages with Merlin:",
      run: 11,
      parts: ["Your messages with ", { id: 2, name: "Merlin", kind: "player" }, ":"],
    });
  });

  it("parses @read's card: a conversation's, with earlier messages, and new messages from anyone, each whose", () => {
    const card = { with: lark, messages: [message, { ...message, number: 13, from: "me", new: false }], earlier: true };
    expect(parseEvent(event("letters", card))).toEqual({ type: "letters", text: "the card as lines", card });
    // Multi-sender unread list (`with: null`): each message requires `other` and `earlier` is forced false.
    const anyone = { with: null, messages: [{ ...message, other: lark }], earlier: true };
    expect(lettersCard(anyone)).toEqual({ ...anyone, earlier: false });
    expect(lettersCard({ with: null, messages: [message], earlier: false })).toBeNull(); // Missing `other`.
    expect(lettersCard({ ...card, messages: [{ ...message, new: "yes" }] })?.messages[0].new).toBe(false);
    for (const bad of [
      { messages: [message], earlier: false }, // Missing `with`.
      { ...card, with: { id: 22 } },
      { ...card, messages: [{ ...message, number: -1 }] },
      { ...card, messages: [{ ...message, text: null }] },
      { ...card, messages: [{ ...message, sent_at: "yesterday" }] },
    ])
      expect(lettersCard(bad)).toBeNull();
  });

  it("parses the compose card, which opens the writing box to whom it names, and draws nothing", () => {
    expect(parseEvent(event("compose", { to: lark }))).toEqual({ type: "compose", to: lark });
    expect(parseEvent(event("compose", { to: { id: 22 } }))).toEqual({ type: "text", text: "the card as lines" });
    // Inbox-kind text event without a `card` falls back to plain text.
    expect(parseEvent({ type: "text", kind: "compose", text: "Type it." })).toEqual({ type: "text", text: "Type it." });
  });

  it("keeps whose a thing on a room's card is, and on no other line", () => {
    const rock = { id: 7, name: "a rock", kind: "thing", owner: { id: 24, name: "Vex" } };
    const text = "Here\nYou see a rock here.";
    const parts = [{ id: 6, name: "Here", kind: "room" }, "\nYou see ", rock, " here."];
    const card = parseEvent({ type: "text", kind: "room", text, parts });
    expect(card).toMatchObject({ type: "card", parts: [parts[0], parts[1], rock, parts[3]] });
    const plain = parseEvent({ type: "text", text: "You see a rock here.", parts: ["You see ", rock, " here."] });
    expect(plain).toEqual({
      type: "text",
      text: "You see a rock here.",
      parts: ["You see ", { id: 7, name: "a rock", kind: "thing" }, " here."],
    });
  });

  it("takes a report's copy of a message, who resolved it and its note, and none of what is not one", () => {
    const report = { id: 1, reporter: null, text: "", where: "", created_at: 5, resolved: false };
    const copy = { sender: { id: 23, name: "Bob" }, sent_at: 1_790_000_000, text: "go away" };
    const reports = [{ ...report, message: copy }, { ...report, id: 2, message: null }, { ...report, id: 3 }];
    expect(reportsOf(reports)).toEqual([
      { ...report, message: copy },
      { ...report, id: 2, message: null },
      { ...report, id: 3 }, // Older server omitting `message`.
    ]);
    for (const bad of [{ ...copy, sender: 23 }, { ...copy, text: null }, { ...copy, sent_at: null }, "go away"])
      expect(reportsOf([{ ...report, message: bad }])[0].message).toBeNull();
    expect(reportsOf({ not: "a list" })).toEqual([]);
    const resolved = { ...report, resolved: true, resolved_by: { id: 2, name: "Merlin" }, note: "Oiled it." };
    expect(reportsOf([resolved])).toEqual([resolved]);
    expect(reportsOf([{ ...resolved, resolved_by: 2, note: 5 }])).toEqual([
      { ...resolved, resolved_by: null, note: "" },
    ]);
  });

  it("takes who locked and unlocked the core, and leaves out what is not one", () => {
    const change = { locked: false, by: { id: 2, name: "Merlin" }, at: 1_790_000_000 };
    expect(coreChangesOf([change, { ...change, by: null }, { ...change, locked: "no" }, { at: 5 }, "x"])).toEqual([
      change,
      { ...change, by: null },
    ]);
    expect(coreChangesOf(undefined)).toEqual([]);
  });

  it("says how long ago, in its largest whole unit, as the server's @inbox does", () => {
    const now = Date.UTC(2026, 10, 12, 12, 0, 0);
    const ago = (seconds: number) => agoLabel((now - seconds * 1000) / 1000, now);
    expect([ago(5), ago(60), ago(150), ago(3600), ago(7300), ago(86400), ago(3 * 86400 + 5)]).toEqual([
      "just now",
      "1 minute ago",
      "2 minutes ago",
      "1 hour ago",
      "2 hours ago",
      "1 day ago",
      "3 days ago",
    ]);
    expect(agoLabel((now + 60_000) / 1000, now)).toBe("just now"); // Future timestamp (clock skew).
  });
});

describe("builtinsOf", () => {
  it("reads each builtin's name, signature and doc, in the order listed, and a name alone from an older server", () => {
    const listed = [
      { name: "name_of", signature: "name_of(obj: Obj) -> str", doc: "Gives an object's name as it shows it." },
      "ask",
      { name: "fail", signature: 3 },
      { signature: "x()" },
      { name: "" },
      "",
      null,
    ];
    expect(builtinsOf(listed)).toEqual([
      { name: "name_of", signature: "name_of(obj: Obj) -> str", doc: "Gives an object's name as it shows it." },
      { name: "ask", signature: "", doc: "" },
      { name: "fail", signature: "", doc: "" },
    ]);
    expect(builtinsOf(undefined)).toEqual([]);
  });
});

describe("the guides", () => {
  it("fetches a page by its path, and their index, as JSON to be checked", async () => {
    const server = mockServer();
    const page = await fetchGuide("/guide/programming/commands");
    expect(page.found && page.html).toMatch(/<h1>Commands<\/h1>/);
    expect(sent(server, "GET", "/guide/programming/commands")).toHaveLength(1);
    const index = await fetchGuideIndex();
    expect(index.found && (index.index as { sections: unknown[] }).sections).toHaveLength(6);
    withoutRoutes(server, /^\/guide\//);
    expect(await fetchGuideIndex()).toEqual({ found: false });
    expect(await fetchGuide("/guide/playing/")).toEqual({ found: false, guides: false });
  });
});

describe("verbsByName", () => {
  it("orders verbs by name, case aside, keeping each as it came, and two of one name in the order they came", () => {
    const verb = (name: string, defined_on: number): VerbInfo => ({
      name,
      defined_on,
      owner: { id: 2, name: "Merlin" },
      perms: "rx",
      commands: [],
      readable: true,
      editable: false,
    });
    const came = [verb("zap", 6), verb("look", 3), verb("Bark", 6), verb("bark", 1)];
    came.push(verb("_hidden", 6), verb("apple", 6));
    const sorted = verbsByName(came);
    expect(sorted.map((v) => [v.name, v.defined_on])).toEqual([
      ["_hidden", 6],
      ["apple", 6],
      ["Bark", 6],
      ["bark", 1],
      ["look", 3],
      ["zap", 6],
    ]);
    expect(sorted[0]).toBe(came[4]); // Keeps original object identity.
    expect(came.map((v) => v.name)).toEqual(["zap", "look", "Bark", "bark", "_hidden", "apple"]); // Does not mutate input.
  });
});

describe("labels", () => {
  it("says how long until a time, roughly", () => {
    const now = Date.UTC(2026, 9, 25, 9, 0, 0);
    const at = (seconds: number) => new Date(now + seconds * 1000).toISOString();
    expect(untilLabel(at(-5), now)).toBe("due now");
    expect(untilLabel(at(40), now)).toBe("in 40 s");
    expect(untilLabel(at(150), now)).toBe("in 3 min");
    expect(untilLabel(at(3599), now)).toBe("in 1 h");
    expect(untilLabel(at(5 * 3600), now)).toBe("in 5 h");
    expect(untilLabel(at(4 * 86400), now)).toBe("in 4 days");
    expect(untilLabel(now / 1000 + 30, now)).toBe("in 30 s"); // Unix epoch seconds.
    expect(untilLabel("soon", now)).toBe("soon");
  });

  it("lists words as the world's text does", () => {
    expect(englishList([])).toBe("");
    expect(englishList(["a rock"])).toBe("a rock");
    expect(englishList(["a rock", "a lamp"])).toBe("a rock and a lamp");
    expect(englishList(["Alice", "Bob", "Carol"])).toBe("Alice, Bob and Carol");
  });

  it("says which Moot this is: v before a number, a tag as it is, and nothing for none", () => {
    expect(versionLabel("0.1.4")).toBe("Moot v0.1.4");
    expect(versionLabel("v0.1.4")).toBe("Moot v0.1.4");
    expect(versionLabel("dev")).toBe("Moot dev");
    expect([versionLabel(""), versionLabel("  "), versionLabel(undefined), versionLabel(null)]).toEqual([
      null,
      null,
      null,
      null,
    ]);
  });

  it("says how bad a diagnostic is, and how many there are, of each", () => {
    expect(["warn", "warning", "information", "info", "hint", "error", "fatal", undefined].map(severity)).toEqual([
      "warning",
      "warning",
      "info",
      "info",
      "hint",
      "error",
      "error",
      "error",
    ]);
    const at = (s: string) => ({ line: 1, col: 1, message: "", severity: s as "error" });
    expect(countLabel([])).toBe("no problems");
    expect(countLabel([at("error")])).toBe("1 error");
    expect(countLabel([at("warn"), at("hint")])).toBe("1 warning and 1 note");
    expect(countLabel([at("error"), at("error"), at("warning"), at("info"), at("hint")])).toBe(
      "2 errors, 1 warning and 2 notes",
    );
  });

  it("knows an object value", () => {
    expect(isObjValue(objValue(7))).toBe(true);
    expect(isObjValue({ __obj__: 7, extra: 1 })).toBe(false);
    expect(isObjValue({ __obj__: "7" })).toBe(false);
    expect(isObjValue([7])).toBe(false);
  });
});

describe("api", () => {
  it("sends JSON to the contract's paths", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    await api.saveVerb(ROOM, "look", { source: "def look():\n    pass\n", commands: ["look"] });
    expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`)[0].body).toEqual({
      source: "def look():\n    pass\n",
      commands: ["look"],
    });
    await api.search("grey rock");
    expect(server.log).toContain("GET /api/objects?q=grey%20rock");
    await api.check(ROOM, "look", "x = 1\n");
    expect(sent(server, "POST", "/api/check")[0].body).toEqual({ object: ROOM, verb: "look", source: "x = 1\n" });
  });

  it("formats source at the contract's path, and reads the line of a syntax error from its refusal", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    expect(await api.format("f( x,y )\n")).toEqual({ source: "f(x, y)\n" });
    expect(sent(server, "POST", "/api/format")[0].body).toEqual({ source: "f( x,y )\n" });
    const refused = await api.format("x = 1\ndef f()\n").catch((e) => e);
    expect(refused).toMatchObject({ status: 400 });
    expect(syntaxErrorLine(refused)).toBe(2);
    expect(syntaxErrorLine(new ApiError(400, "No.", { error: "No." }))).toBeNull();
    expect(syntaxErrorLine(new ApiError(503, "Busy.", { error: "Busy.", line: 2 }))).toBeNull();
    expect(syntaxErrorLine(new ApiError(400, "No.", { error: "No.", line: "2" }))).toBeNull();
    expect(syntaxErrorLine(new NetworkError())).toBeNull();
  });

  it("throws the server's refusal, with its status", async () => {
    mockServer();
    const refused = await api.me().catch((e) => e);
    expect(refused).toBeInstanceOf(ApiError);
    expect(refused).toMatchObject({ status: 401, message: "Not logged in." });
  });

  it("sends a message at the contract's path as the session's player, and nothing else of the inbox", async () => {
    const server = mockServer({ loggedIn: "alice" });
    await api.sendMessage(MERLIN, "one\ntwo");
    expect(server.log.filter((l) => l.includes("/api/inbox"))).toEqual([`POST /api/inbox/${MERLIN}`]);
    expect(sent(server, "POST", `/api/inbox/${MERLIN}`)[0].body).toEqual({ text: "one\ntwo" });
    expect(server.messages.find((m) => m.owner === MERLIN)?.text).toBe("one\ntwo");
    // Rate-limit refusal returns 429.
    server.messagesPerHour = 0;
    await expect(api.sendMessage(MERLIN, "three")).rejects.toMatchObject({ status: 429 });
    // Resolving a report omits the body when no note is provided.
    server.grant(ALICE, "admin");
    const report = server.report(MERLIN, "A rock in the way.");
    await api.resolveReport(report.id);
    await api.resolveReport(report.id, "  Moved it.  ");
    expect(sent(server, "POST", `/api/admin/reports/${report.id}/resolve`).map((r) => r.body)).toEqual([
      undefined,
      { note: "Moved it." },
    ]);
  });

  it("returns nothing for 204", async () => {
    mockServer({ loggedIn: "merlin" });
    await expect(api.deleteVerb(ROOM, "look")).resolves.toBeUndefined();
  });

  it("administers players at the contract's paths", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    expect(
      (await api.adminPlayers()).map((p) => [p.id, p.login, p.objects, p.schedules, p.quota, p.grants]),
    ).toEqual([
      [2, "merlin", 11, 1, { objects: null, schedules: null }, ["wizard"]],
      [ALICE, "alice", 0, 1, { objects: null, schedules: null }, ["programmer"]],
    ]);
    await api.setPlayerQuota(ALICE, "objects", 12);
    await api.setPlayerQuota(ALICE, "objects", null);
    await api.setPlayerGrants(ALICE, ["programmer", "admin"]);
    await api.setPlayerQuota(ALICE, "schedules", 4);
    expect(server.scheduleQuotas.get(ALICE)).toBe(4);
    expect(await api.adminSettings()).toEqual({
      default_quota: 5,
      signup: true,
      default_grants: ["programmer"],
      public_url: null,
      world_name: MOCK_WORLD,
      terms: "",
      min_age: 0,
      motd: "",
      default_schedules: 10,
      password_min_length: 10,
      password_classes: 0,
      new_player_prototype: null,
      new_player_features: [],
    });
    expect(await api.setAdminSettings({ default_quota: 8, signup: false })).toMatchObject({
      default_quota: 8,
      signup: false,
    });
    await api.setAdminSettings({ default_grants: [], public_url: "https://moot.example.org" });
    expect(server.requests.map((r) => [r.method, r.path, r.body])).toEqual([
      ["GET", "/api/admin/players", undefined],
      ["PUT", `/api/admin/players/${ALICE}`, { quota: { objects: 12 } }],
      ["PUT", `/api/admin/players/${ALICE}`, { quota: { objects: null } }],
      ["PUT", `/api/admin/players/${ALICE}`, { grants: ["programmer", "admin"] }],
      ["PUT", `/api/admin/players/${ALICE}`, { quota: { schedules: 4 } }],
      ["GET", "/api/admin/settings", undefined],
      ["PUT", "/api/admin/settings", { default_quota: 8, signup: false }],
      ["PUT", "/api/admin/settings", { default_grants: [], public_url: "https://moot.example.org" }],
    ]);
    // Grants are canonicalized in server order: wizard, admin, programmer.
    expect([server.grantsOf(ALICE), server.defaultGrants, server.publicUrl]).toEqual([
      ["admin", "programmer"],
      [],
      "https://moot.example.org",
    ]);
  });

  it("asks consent, and deletes and moderates accounts, at the contract's paths", async () => {
    const server = mockServer();
    server.minAge = 13;
    server.terms = "Be kind.";
    expect((await api.auth()).consent).toEqual({ min_age: 13, terms: true });
    await expect(api.signup("bob", "a long password")).rejects.toMatchObject({ status: 400 });
    await api.signup("bob", "a long password", undefined, true);
    expect((await api.me()).consent).toMatchObject({ terms_changed: false });
    server.terms = "Be kind, and tidy.";
    expect((await api.me()).consent).toMatchObject({ terms_changed: true });
    await api.acceptTerms();
    expect((await api.me()).consent?.terms_changed).toBe(false);
    await expect(api.deleteAccount("bobby", "keep", "a long password")).rejects.toMatchObject({ status: 400 });
    await api.deleteAccount("bob", "keep", "a long password");
    await expect(api.me()).rejects.toMatchObject({ status: 401 });

    server.session = server.accounts[0]; // Merlin
    server.report(ALICE, "Shouting.");
    expect((await api.me()).open_reports).toBe(1);
    await api.setPlayerDisabled(ALICE, true);
    await api.bootPlayer(ALICE);
    const [report] = await api.reports();
    expect(report).toMatchObject({ reporter: { id: ALICE, name: "Alice" }, text: "Shouting.", resolved: false });
    await api.resolveReport(report.id);
    await api.deleteReport(report.id);
    await api.deletePlayer(ALICE, "delete");
    expect(server.requests.slice(-7).map((r) => [r.method, r.path, r.body])).toEqual([
      ["GET", "/api/me", undefined],
      ["PUT", `/api/admin/players/${ALICE}`, { disabled: true }],
      ["POST", `/api/admin/players/${ALICE}/boot`, undefined],
      ["GET", "/api/admin/reports", undefined],
      ["POST", `/api/admin/reports/${report.id}/resolve`, undefined],
      ["DELETE", `/api/admin/reports/${report.id}`, undefined],
      ["DELETE", `/api/admin/players/${ALICE}`, { objects: "delete" }],
    ]);
    expect(sent(server, "POST", "/api/signup").map((r) => r.body)).toEqual([
      { login: "bob", password: "a long password" },
      { login: "bob", password: "a long password", accept: true },
    ]);
    expect(sent(server, "POST", "/api/account/accept").map((r) => r.body)).toEqual([{}]);
    expect(sent(server, "DELETE", "/api/account").map((r) => r.body)).toEqual([
      { confirm: "bobby", password: "a long password", objects: "keep" },
      { confirm: "bob", password: "a long password", objects: "keep" },
    ]);
    expect(server.accounts.map((a) => a.login)).toEqual(["merlin"]);
  });

  it("lets only a wizard give or take away wizard or admin, and keeps the last wizard one", async () => {
    const server = mockServer({ loggedIn: "alice" });
    await expect(api.adminPlayers()).rejects.toMatchObject({ status: 403 });
    server.grant(ALICE, "programmer", "admin");
    expect((await api.me()).grants).toEqual(["admin", "programmer"]);
    expect(await api.adminPlayers()).toHaveLength(2);
    await expect(api.setPlayerGrants(MERLIN, [])).rejects.toMatchObject({ status: 403 });
    await expect(api.setAdminSettings({ default_grants: ["admin"] })).rejects.toMatchObject({ status: 403 });
    await api.setPlayerGrants(MERLIN, ["programmer", "wizard"]); // Keeps wizard/admin unchanged.
    expect(server.grantsOf(MERLIN)).toEqual(["wizard", "programmer"]);

    server.session = server.accounts[0]; // Merlin
    await expect(api.setPlayerGrants(MERLIN, ["admin"])).rejects.toMatchObject({ status: 409 });
    await expect(api.setAdminSettings({ default_grants: ["wizard"] })).rejects.toMatchObject({ status: 400 });
  });

  it("makes, lists and revokes invitations at the contract's paths, and signs up with one", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    server.signupOpen = false;
    const made = await api.createInvite({ uses: 2, expires_in_days: 3, note: "For Bob." });
    expect(made).toMatchObject({
      code: "invite-2",
      path: "/?invite=invite-2",
      uses_left: 2,
      note: "For Bob.",
      valid: true,
      used_by: [],
    });
    expect(made.url).toBeNull(); // Null until `public_url` is configured.
    expect(typeof made.created_at).toBe("number");
    expect(inviteLink(made, "https://here.example")).toBe("https://here.example/?invite=invite-2");
    expect(inviteLink({ ...made, url: "https://moot.example.org/?invite=invite-2" })).toBe(
      "https://moot.example.org/?invite=invite-2",
    );
    const unlimited = await api.createInvite({ uses: null, expires_in_days: null, note: "" });
    expect([unlimited.uses_left, unlimited.expires_at]).toEqual([null, null]);
    expect((await api.invites()).map((i) => i.code)).toEqual(["invite-3", "invite-2", MOCK_INVITE]); // Newest first.

    await api.logout();
    expect(await api.invite("invite-2")).toEqual({ valid: true, world: MOCK_WORLD, note: "For Bob." });
    expect(await api.invite("no-such-code")).toEqual({ valid: false });
    await expect(api.signup("Carol", "a long password")).rejects.toMatchObject({ status: 403 });
    expect((await api.signup("Carol", "a long password", "invite-2")).login).toBe("carol");
    await api.logout();
    await api.signup("Dave", "a long password", "invite-2");
    await api.logout();
    expect(await api.invite("invite-2")).toEqual({ valid: false }); // Exhausted.
    await expect(api.signup("Erin", "a long password", "invite-2")).rejects.toMatchObject({
      status: 403,
      message: INVITE_SPENT,
    });
    server.signupOpen = true; // Even with open signup, an explicit spent invite is still rejected.
    await expect(api.signup("Erin", "a long password", "invite-2")).rejects.toMatchObject({ status: 403 });
    server.signupOpen = false;
    for (const login of ["Erin", "Frank", "Grace"]) {
      await api.signup(login, "a long password", "invite-3"); // Unlimited uses.
      await api.logout();
    }
    expect(server.invites.find((i) => i.code === "invite-3")).toMatchObject({
      uses_left: null,
      used_by: ["erin", "frank", "grace"],
    });
    expect(sent(server, "POST", "/api/signup").map((r) => r.body)).toContainEqual({
      login: "Carol",
      password: "a long password",
    });

    server.session = server.accounts[0];
    await api.revokeInvite(made.id);
    expect((await api.invites()).map((i) => [i.code, i.valid])).toEqual([
      ["invite-3", true],
      [MOCK_INVITE, true],
    ]);
    expect(sent(server, "DELETE", `/api/admin/invites/${made.id}`)).toHaveLength(1);
  });

  it("changes a verb's perms alone with PATCH, for its owner or a wizard", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const verb = await api.setVerb(FIRST_ROOM, "fumble", { perms: "x" });
    expect(verb).toMatchObject({ perms: "x", defined_on: FIRST_ROOM });
    expect(sent(server, "PATCH", `/api/objects/${FIRST_ROOM}/verbs/fumble`).map((r) => r.body)).toEqual([
      { perms: "x" },
    ]);
    await expect(api.setVerb(FIRST_ROOM, "fumble", { perms: "rw" })).rejects.toMatchObject({ status: 400 });
    await expect(api.setVerb(FIRST_ROOM, "describe", { perms: "r" })).rejects.toMatchObject({ status: 404 });
  });

  it("lists the things in reach with the commands, in the resolver's order", async () => {
    mockServer({ loggedIn: "merlin" });
    const listed = await api.commands();
    expect(thingsInReach(listed.things).map((t) => [t.name, t.where])).toEqual([
      ["Merlin", "player"],
      ["The First Room", "here"],
      ["a grey rock", "here"],
      ["Alice", "player"],
    ]);
  });

  it("checks the things in reach as the server lists them", () => {
    expect(
      thingsInReach([
        { id: 7, name: "a grey rock", aliases: ["rock", 3, ""], where: "here" },
        { id: { __obj__: 8 }, name: "Polly", where: "held" },
        { id: 9, name: "a gate", aliases: ["north"], where: "somewhere" },
        { id: "10", name: "not one" },
        { id: 11, name: " " },
        null,
        // `where: "inside"` requires a valid `in` container ID.
        { id: 12, name: "a note", aliases: [], where: "inside", in: 7 },
        { id: 13, name: "a coin", aliases: [], where: "inside" },
      ]),
    ).toEqual([
      { id: 7, name: "a grey rock", aliases: ["rock"], where: "here" },
      { id: 8, name: "Polly", aliases: [], where: "held" },
      { id: 9, name: "a gate", aliases: ["north"], where: "here" },
      { id: 12, name: "a note", aliases: [], where: "inside", in: 7 },
    ]);
    expect(thingsInReach(undefined)).toEqual([]); // Older server omitting `things`.
  });

  it("changes whether an object is fertile with PATCH, for its owner or a wizard", async () => {
    const server = mockServer({ loggedIn: "alice" });
    await expect(api.setFertile(ROOM, false)).rejects.toMatchObject({ status: 403 });
    await api.setFertile(ALICE, true);
    expect(server.obj(ALICE).fertile).toBe(true);
    expect(sent(server, "PATCH", `/api/objects/${ALICE}`).map((r) => r.body)).toEqual([{ fertile: true }]);
  });

  it("tells a route the server does not have from a refusal of the API's own", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    // Unknown route returns non-JSON 404 (matching static-file fallback on gateway).
    const unknown = await fetch("/api/no/such/route");
    expect([unknown.status, await unknown.text()]).toEqual([404, "Not Found"]);
    withoutRoutes(server, /^\/api\/admin\//);
    expect(noSuchRoute(await api.adminSettings().catch((e: unknown) => e))).toBe(true);
    // API JSON 404 means the route exists but the resource does not.
    expect(noSuchRoute(await api.object(404).catch((e: unknown) => e))).toBe(false);
    expect(noSuchRoute(new ApiError(403, "No.", { error: "No." }))).toBe(false);
    // Non-JSON 405 also indicates a missing write route; JSON 405 is an API refusal.
    expect(noSuchRoute(new ApiError(405, "That did not work. The server answered 405.", undefined))).toBe(true);
    expect(noSuchRoute(new ApiError(405, "No.", { error: "No." }))).toBe(false);
  });

  it("says when the server cannot be reached", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    await expect(api.me()).rejects.toThrow("Could not reach the server.");
  });

  it("tells a request that could not reach the server from one the server answered", async () => {
    const failed = () => api.me().catch((e: unknown) => e);
    const answering = (status: number, body: string) =>
      vi.stubGlobal("fetch", () => Promise.resolve(new Response(body, { status })));
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    expect(unreachable(await failed())).toBe(true);
    // Gateway 502/503/504 errors and server 503 busy responses count as unreachable.
    for (const status of [502, 503, 504]) {
      answering(status, "<html><body>Bad Gateway</body></html>");
      expect(unreachable(await failed()), String(status)).toBe(true);
    }
    answering(503, JSON.stringify({ error: "The world is busy. Try again in a moment." }));
    expect(unreachable(await failed())).toBe(true);
    // Application-level HTTP errors reached the server and are not unreachable.
    for (const status of [401, 403, 404, 429, 500]) {
      answering(status, JSON.stringify({ error: "No." }));
      expect(unreachable(await failed()), String(status)).toBe(false);
    }
    expect(unreachable(new Error("Something else."))).toBe(false);
  });

  it("ends a check or a logout when its signal is aborted, as a request that reached no server", async () => {
    // Aborting during connection or response streaming maps to `NetworkError` (unreachable).
    const aborted = () => new DOMException("This operation was aborted.", "AbortError");
    const asked: RequestInit[] = [];
    const hanging = (_: unknown, init: RequestInit) => {
      asked.push(init);
      return new Promise<Response>((_, reject) => init.signal?.addEventListener("abort", () => reject(aborted())));
    };
    const cutOff = (_: unknown, init: RequestInit) => {
      asked.push(init);
      const body = new ReadableStream({
        start(stream) {
          stream.enqueue(new TextEncoder().encode('{"login": "al'));
          init.signal?.addEventListener("abort", () => stream.error(aborted()));
        },
      });
      return Promise.resolve(new Response(body, { status: 200, headers: { "Content-Type": "application/json" } }));
    };
    for (const fetching of [hanging, cutOff]) {
      vi.stubGlobal("fetch", fetching);
      for (const ask of [api.me, api.logout]) {
        const controller = new AbortController();
        const failed = ask(controller.signal).catch((e: unknown) => e);
        await Promise.resolve();
        expect(asked.at(-1)?.signal).toBe(controller.signal);
        controller.abort();
        const error = await failed;
        expect(error, fetching.name).toBeInstanceOf(NetworkError);
        expect(unreachable(error)).toBe(true);
      }
    }
    // Calls without an explicit `signal` omit the `signal` property from `fetch` init.
    vi.stubGlobal("fetch", (_: unknown, init: RequestInit) => {
      asked.push(init);
      return Promise.resolve(new Response("{}", { status: 200 }));
    });
    await api.me();
    await api.logout();
    await api.auth();
    expect(asked.slice(-3).map((init) => "signal" in init)).toEqual([false, false, false]);
  });

  it("builds by form at the contract's paths", async () => {
    const server = mockServer({ loggedIn: "alice" });
    expect(await api.me()).toEqual({
      login: "alice",
      player: ALICE,
      name: "Alice",
      wizard: false,
      quota: { objects: { used: 0, limit: 5 }, tasks: { used: 2, limit: 3 } },
      grants: ["programmer"],
      identity: null,
      has_password: true,
      consent: { accepted_at: null, terms_changed: false },
      status: "offline",
      passkeys: 0,
    });
    const gallery = await api.gallery();
    expect(gallery.map((p) => [p.id, p.name, p.declared.map((d) => `${d.name}: ${d.type}`)])).toEqual([
      [
        CHATTERBOX,
        "Generic Chatterbox",
        [
          "name: str",
          "description: text",
          "take_msg: str",
          "otake_msg: str",
          "drop_msg: str",
          "odrop_msg: str",
          "greeting: str",
          "replies: dict",
        ],
      ],
      [
        PET,
        "Generic Pet",
        [
          "sound: str",
          "story: text",
          "lives: int",
          "speed: float",
          "friendly: bool",
          "tricks: list",
          "treats: dict",
          "home: obj",
        ],
      ],
    ]);
    expect(gallery[0].declared.find((d) => d.name === "replies")).toEqual({
      name: "replies",
      type: "dict",
      description: "The words it listens for, each with what it says back.",
      default: { hello: "Hello to you too." },
    });

    const polly = await api.create({ parent: CHATTERBOX, name: "Polly", where: "here", props: { greeting: "Hi." } });
    expect(server.log).toContain("POST /api/objects");
    expect(polly).toMatchObject({ name: "Polly", owner: { id: ALICE }, location: { id: FIRST_ROOM } });
    // `name` is an object attribute, not a declared property on the instance.
    expect(polly.declared).toEqual([
      "description",
      "take_msg",
      "otake_msg",
      "drop_msg",
      "odrop_msg",
      "greeting",
      "replies",
    ]);
    expect(polly.props.find((p) => p.name === "greeting")).toMatchObject({
      value: "Hi.",
      declared: { type: "str", description: "What it says to whoever arrives." },
    });
    expect(polly.props.find((p) => p.name === "aliases")?.declared).toBeNull();

    // Only the property's defining owner (Merlin here) may modify its permissions.
    await expect(api.setProp(polly.id, "greeting", "Hello.", "r")).rejects.toMatchObject({ status: 403 });
    expect(sent(server, "PUT", `/api/objects/${polly.id}/props/greeting`)[0].body).toEqual({
      value: "Hello.",
      perms: "r",
    });
    await expect(api.recycle(polly.id)).resolves.toBeUndefined();
    expect(server.log).toContain(`DELETE /api/objects/${polly.id}`);

    expect((await api.tasks()).map((t) => [t.id, t.kind])).toEqual([
      [24, "suspended"],
      [25, "schedule"],
    ]);
    await expect(api.killTask(24)).resolves.toBeUndefined();
    expect(server.log).toContain("DELETE /api/tasks/24");
  });

  it("is refused a value of the wrong type, a parent with children, and an object over the quota", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const refusal = (p: Promise<unknown>) =>
      p.then(
        () => null,
        (e: ApiError) => [e.status, e.message],
      );
    expect(await refusal(api.create({ parent: PET, name: "Rex", where: "here", props: { lives: "nine" } }))).toEqual([
      400,
      'lives is declared int, and "nine" is not one.',
    ]);
    const rex = await api.create({ parent: PET, name: "Rex", where: "inventory" });
    expect(await refusal(api.setProp(rex.id, "home", 6))).toEqual([400, "home is declared obj, and 6 is not one."]);
    const pup = await api.create({ parent: rex.id, name: "Pup", where: "inventory" });
    expect(await refusal(api.recycle(rex.id))).toEqual([
      409,
      "Rex has children. Recycle them or give them another parent first.",
    ]);
    server.objectLimit = 2;
    expect(await refusal(api.create({ parent: PET, name: "Spot", where: "here" }))).toEqual([
      429,
      "You own 2 objects, which is your quota.",
    ]);
    // Singular phrasing when limit is 1.
    await api.recycle(pup.id);
    server.objectLimit = 1;
    expect(await refusal(api.create({ parent: PET, name: "Spot", where: "here" }))).toEqual([
      429,
      "You own 1 object, which is your quota.",
    ]);
  });

  it("says how many objects a player owns, one as one, in its quota's refusals", () => {
    expect([objectsLabel(0), objectsLabel(1), objectsLabel(2)]).toEqual(["0 objects", "1 object", "2 objects"]);
  });
});

describe("WorldSocket", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  /** Advances fake timers by `ms` plus a small buffer for mock socket open/close callbacks. */
  async function settle(ms: number) {
    await vi.advanceTimersByTimeAsync(ms);
    await vi.advanceTimersByTimeAsync(5);
  }

  /** Wait exceeding the reconnect greeting hold window so un-resumed greetings flush. */
  const GREETING = 300;

  function open(server: MockServer, more: Partial<WorldSocketOptions> = {}) {
    const events: WorldEvent[] = [];
    const statuses: Status[] = [];
    const loggedOut = vi.fn();
    const kicked = vi.fn();
    const replaced = vi.fn();
    vi.stubGlobal("fetch", server.fetch);
    vi.stubGlobal("WebSocket", server.WebSocket);
    const socket = new WorldSocket({
      onEvent: (e) => events.push(e),
      onStatus: (s) => statuses.push(s),
      onLoggedOut: loggedOut,
      onKicked: kicked,
      onReplaced: replaced,
      url: "ws://mock/ws",
      ...more,
    });
    socket.start();
    return { socket, events, statuses, loggedOut, kicked, replaced };
  }

  const said = (events: WorldEvent[]) => events.flatMap((e) => (e.type === "system" ? [e.text] : []));

  /** Wraps `accept` to emit greeting/MOTD before `resumed` (simulating a server that greets every socket). */
  function greetingFirst(accept: (s: MockSocket) => void) {
    return (s: MockSocket) => {
      const emit = s.emit.bind(s);
      s.emit = (event: object) => {
        if ((event as { type?: string }).type === "resumed") {
          emit({ type: "system", text: "Connected as Alice (#8)." });
          emit({ type: "system", kind: "motd", text: "Welcome." });
        }
        emit(event);
      };
      accept(s);
    };
  }

  it("sends commands once open", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const { socket, events, statuses } = open(server);
    expect(socket.send("look")).toBe(false); // Socket is still connecting.
    await vi.advanceTimersByTimeAsync(0);
    expect(statuses.at(-1)).toEqual({ state: "connected", text: "Connected" });
    expect(socket.send("say hi")).toBe(true);
    expect(server.socket.sent).toEqual([{ type: "command", line: "say hi" }]);
    await vi.advanceTimersByTimeAsync(0);
    expect(events.map((e) => ("text" in e ? e.text : e.type))).toEqual(["Connected as Alice (#8).", 'You say, "hi"']);
    socket.stop();
  });

  it("passes on what the mock says of the quota as @create, @dig and @recycle, and the API, change it", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const { socket, events } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    const quotas = () => events.flatMap((e) => (e.type === "quota" ? [e.quota.objects] : []));
    const line = async (text: string) => {
      socket.send(text);
      await vi.advanceTimersByTimeAsync(0);
    };
    await line("@create a paper crane");
    const created = /^You create a paper crane \(#\d+\)\.$/;
    expect(events.at(-2)).toEqual({ type: "text", text: expect.stringMatching(created), run: expect.any(Number) });
    expect(quotas()).toEqual([{ used: 1, limit: 5 }]);
    await line("@dig up to The Attic"); // Creates 3 objects: room + two exits.
    const dug = /^You dig up to The Attic \(#\d+\), with an exit back down\.$/;
    expect(events.at(-2)).toEqual({ type: "text", text: expect.stringMatching(dug), run: expect.any(Number) });
    expect(quotas().at(-1)).toEqual({ used: 4, limit: 5 });
    await line("@dig north to The Cellar"); // Exceeds remaining quota of 1.
    expect(events.at(-1)).toEqual({ type: "error", text: "That needs 3 objects. You can own 1 more." });
    expect(quotas()).toHaveLength(2);
    await line("@recycle paper crane");
    await line("yes");
    expect(quotas().at(-1)).toEqual({ used: 3, limit: 5 });
    // REST mutations also emit socket quota updates.
    const made = await api.create({ parent: PET, name: "Tibbles", where: "inventory" });
    const quota = { objects: { used: 4, limit: 5 }, tasks: { used: 2, limit: 3 } };
    expect(events.at(-1)).toEqual({ type: "quota", quota });
    await api.recycle(made.id);
    expect(quotas().at(-1)).toEqual({ used: 3, limit: 5 });
    // Failed recycle of another player's object emits no quota update.
    await api.recycle(ROCK).catch(() => {});
    expect(quotas()).toHaveLength(5);
    socket.stop();
  });

  it("reconnects with backoff, saying nothing of the loss but in its status", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const { socket, events, statuses } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    server.socket.drop();
    await vi.advanceTimersByTimeAsync(0);
    expect(said(events)).toEqual(["Connected as Alice (#8)."]); // No "Disconnected." message yet.
    expect(statuses.at(-1)).toEqual({ state: "disconnected", text: "Disconnected. Trying again in 1s…", retryIn: 1 });
    // Server stays down; each retry doubles the backoff.
    const accept = server.accept.bind(server);
    server.accept = (s) => s.drop();
    await settle(1000);
    expect(statuses.at(-1)).toEqual({ state: "disconnected", text: "Disconnected. Trying again in 2s…", retryIn: 2 });
    await settle(2000);
    expect(statuses.at(-1)).toEqual({ state: "disconnected", text: "Disconnected. Trying again in 4s…", retryIn: 4 });
    server.accept = accept;
    await settle(4000);
    expect(statuses.at(-1)).toEqual({ state: "connected", text: "Connected" });
    await settle(GREETING);
    // Without presence grace, reconnecting produces a fresh greeting.
    expect(said(events)).toEqual(["Connected as Alice (#8).", "Connected as Alice (#8)."]);
    expect(server.sockets).toHaveLength(4);
    socket.stop();
  });

  it("says Disconnected. once a socket lost has been away about the grace, and greets it fresh after", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    server.motd = "Welcome.";
    const { socket, events } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    const accept = server.accept.bind(server);
    server.accept = (s) => s.drop(); // Keep rejecting reconnect attempts.
    server.socket.drop(1006);
    await settle(DISCONNECTED_AFTER - 1000);
    expect(said(events)).toEqual(["Connected as Alice (#8)."]);
    expect(DISCONNECTED_AFTER).toBe(90_000); // Matches default server presence grace.
    await settle(1000);
    expect(said(events)).toEqual(["Connected as Alice (#8).", "Disconnected."]);
    await settle(5 * 60_000); // "Disconnected." is emitted only once while retrying.
    expect(said(events)).toEqual(["Connected as Alice (#8).", "Disconnected."]);
    server.accept = accept;
    await settle(30_000);
    await settle(GREETING);
    expect(said(events)).toEqual(["Connected as Alice (#8).", "Disconnected.", "Connected as Alice (#8)."]);
    expect(events.filter((e) => e.type === "motd")).toHaveLength(2);
    expect(events.some((e) => e.type === "resumed")).toBe(false);
    socket.stop();
  });

  it("says nothing more of a loss once a socket comes back within the grace, nor once it stops", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    server.presenceGrace = true;
    const { socket, events } = open(server, { disconnectedAfter: 5000 });
    await vi.advanceTimersByTimeAsync(0);
    server.socket.drop(1006);
    await settle(1000); // Reconnects on the first retry.
    await settle(10_000);
    expect(said(events)).toEqual(["Connected as Alice (#8)."]);
    server.socket.drop(1006);
    socket.stop();
    await settle(10_000);
    expect(said(events)).toEqual(["Connected as Alice (#8)."]);
  });

  it("says how long the player was away as a socket resumes the grace, and passes on no greeting with it", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    server.presenceGrace = true;
    server.motd = "Welcome.";
    const { socket, events } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    expect(events.map((e) => e.type)).toEqual(["system", "motd"]); // Initial page socket receives a full greeting.
    const accept = server.accept.bind(server);
    server.accept = (s) => s.drop(); // Reject reconnect attempts while away.
    server.socket.drop(1006);
    server.tell({ type: "text", text: "Bob waves." });
    await settle(41_000);
    // Server sends a greeting before the resume event; the client suppresses it.
    server.accept = greetingFirst(accept);
    setHidden(false); // Becoming visible triggers an immediate reconnect.
    await settle(GREETING);
    const after = events.slice(2);
    expect(after).toEqual([
      { type: "resumed", missed: 1, dropped: 0, away: expect.any(Number) },
      { type: "text", text: "Bob waves." },
    ]);
    const away = (after[0] as { away: number }).away;
    expect(away).toBeGreaterThanOrEqual(41_000);
    expect(away).toBeLessThan(42_000);
    socket.stop();
  });
  it("measures no time away on a page's first socket, which resumes a grace greeted as a new page", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    server.presenceGrace = true;
    server.motd = "Welcome.";
    const first = open(server);
    await vi.advanceTimersByTimeAsync(0);
    server.socket.drop(1006); // Simulate a reload where the old socket drops while presence grace remains active.
    first.socket.stop();
    server.tell({ type: "text", text: "Bob waves." });
    const { socket, events } = open(server); // New page opens a fresh socket.
    await settle(GREETING);
    expect(events.map((e) => ("text" in e ? e.text : e))).toEqual([
      "Connected as Alice (#8).",
      "Welcome.",
      { type: "resumed", missed: 1, dropped: 0 },
      "Bob waves.",
      // Server also sends the current room description for a fresh page.
      "The First Room",
      "A bare room. Anyone can @dig an exit from it.",
      "You see Merlin, a grey rock here.",
    ]);
    socket.stop();
  });

  it("stays closed after a boot (4002), with what the server said, asking nothing, until started again", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const { socket, events, statuses, loggedOut, kicked } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    server.closeSessions(ALICE, CLOSE_BOOTED, "An admin has disconnected you.");
    await settle(60_000);
    expect(kicked).toHaveBeenCalledExactlyOnceWith("An admin has disconnected you.");
    expect(said(events)).toEqual(["Connected as Alice (#8).", "An admin has disconnected you."]);
    expect(statuses.at(-1)).toEqual({ state: "disconnected", text: "Disconnected" });
    expect([server.sockets.length, loggedOut.mock.calls.length, server.log]).toEqual([1, 0, []]);

    // Reconnecting manually restores the socket using the existing session.
    socket.start();
    await vi.advanceTimersByTimeAsync(0);
    expect(statuses.at(-1)?.state).toBe("connected");
    expect(server.sockets).toHaveLength(2);
    socket.stop();
  });

  it("says what a boot's close said in its reason alone, or that the player was disconnected", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const { socket, events, kicked } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    server.socket.drop(CLOSE_BOOTED, "Booted by Merlin.");
    expect(kicked).toHaveBeenLastCalledWith("Booted by Merlin.");
    socket.start();
    await vi.advanceTimersByTimeAsync(0);
    server.socket.emit({ type: "text", text: "You see a grey rock here." }); // Non-system text is not a boot reason.
    server.socket.drop(CLOSE_BOOTED);
    expect(kicked).toHaveBeenLastCalledWith(BOOTED);
    expect(said(events).filter((t) => !t.startsWith("Connected"))).toEqual(["Booted by Merlin.", BOOTED]);
  });

  it("stops when the server ends the session (4000), with what it said of it", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const { loggedOut, kicked } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    server.closeSessions(ALICE, CLOSE_LOGGED_OUT, "Your account has been disabled.");
    await settle(60_000);
    expect(loggedOut).toHaveBeenCalledExactlyOnceWith("Your account has been disabled.");
    expect([server.sockets.length, kicked.mock.calls.length, server.log]).toEqual([1, 0, []]);
  });

  it("stops when the player leaves by @quit (4000), and says they left, the session good still", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const left = vi.fn();
    const { socket, loggedOut, kicked } = open(server, { onLeft: left });
    await vi.advanceTimersByTimeAsync(0);
    expect(socket.send("@quit")).toBe(true);
    await settle(60_000);
    expect(left).toHaveBeenCalledExactlyOnceWith(QUIT);
    expect([loggedOut.mock.calls.length, kicked.mock.calls.length, server.sockets.length]).toEqual([0, 0, 1]);
    expect(server.log).toEqual(["GET /api/me"]); // Verifies the session once via /api/me.
  });

  it("takes a 4000 that ends the session as a logout, with onLeft too", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const left = vi.fn();
    const { loggedOut } = open(server, { onLeft: left });
    await vi.advanceTimersByTimeAsync(0);
    server.closeSessions(ALICE, CLOSE_LOGGED_OUT, "Your account has been disabled.");
    await settle(60_000);
    expect(loggedOut).toHaveBeenCalledExactlyOnceWith("Your account has been disabled.");
    expect(left).not.toHaveBeenCalled();
    expect(server.sockets).toHaveLength(1);
  });

  // On close 4000, the client checks /api/me to distinguish @quit from logout. If the check cannot reach the server,
  // treat the session as still valid (onLeft) so the reconnect button can retry.
  it("says the player left after a 4000 when /api/me answers or can't reach the server, and else logged out", async () => {
    const answers: [string, () => Promise<Response>, "left" | "logged out"][] = [
      ["200", () => Promise.resolve(Response.json({ login: "alice", player: ALICE, name: "Alice" })), "left"],
      ["401", () => Promise.resolve(Response.json({ error: "Not logged in." }, { status: 401 })), "logged out"],
      ["no network", () => Promise.reject(new TypeError("Failed to fetch")), "left"],
      ["503", () => Promise.resolve(new Response("<h1>Service Unavailable</h1>", { status: 503 })), "left"],
      ["500", () => Promise.resolve(new Response("Internal Server Error", { status: 500 })), "logged out"],
    ];
    for (const [name, answer, expected] of answers) {
      vi.useFakeTimers();
      const server = new MockServer({ loggedIn: "alice" });
      const left = vi.fn();
      const { socket, loggedOut, kicked } = open(server, { onLeft: left });
      await vi.advanceTimersByTimeAsync(0);
      const asked: string[] = [];
      vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
        const path = new URL(String(input), "http://mock").pathname;
        if (path !== "/api/me") return server.fetch(input, init);
        asked.push(path);
        return answer();
      });
      expect(socket.send("@quit")).toBe(true);
      await settle(60_000);
      expect(asked, name).toEqual(["/api/me"]);
      if (expected === "left") expect(left, name).toHaveBeenCalledExactlyOnceWith(QUIT);
      else expect(loggedOut, name).toHaveBeenCalledExactlyOnceWith(QUIT);
      expect([left.mock.calls.length + loggedOut.mock.calls.length, kicked.mock.calls.length], name).toEqual([1, 0]);
      expect(server.sockets, name).toHaveLength(1); // Socket stays closed without reconnecting.
      vi.useRealTimers();
    }
  });

  it("says nothing of a 4000 once it is stopped, while it asks whether the session is good", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const left = vi.fn();
    const { socket, loggedOut } = open(server, { onLeft: left });
    await vi.advanceTimersByTimeAsync(0);
    server.quit();
    socket.stop(); // Stopped before the /api/me check completes (e.g., menu logout).
    await settle(60_000);
    expect([left.mock.calls.length, loggedOut.mock.calls.length]).toEqual([0, 0]);
  });

  /** Toggle document visibility and dispatch visibilitychange. */
  function setHidden(hidden: boolean) {
    Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (hidden ? "hidden" : "visible") });
    document.dispatchEvent(new Event("visibilitychange"));
  }

  afterEach(() => {
    // Restore jsdom's default visible state.
    Reflect.deleteProperty(document, "hidden");
    Reflect.deleteProperty(document, "visibilityState");
  });

  it("closes with 4001 as the page goes, saying nothing, and connects again if it comes back", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const { socket, events, statuses } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    window.dispatchEvent(new Event("pagehide"));
    expect(server.socket.closedWith).toEqual({ code: CLOSE_LEAVING, reason: "leaving" });
    await settle(60_000);
    expect(server.sockets).toHaveLength(1); // Intentional unload: no disconnect message and no reconnect.
    expect(said(events)).toEqual(["Connected as Alice (#8)."]);
    // Reconnect immediately when restored from bfcache.
    window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted: true }));
    await vi.advanceTimersByTimeAsync(0);
    expect(server.sockets).toHaveLength(2);
    expect(statuses.at(-1)?.state).toBe("connected");
    socket.stop();
    expect(server.socket.closedWith?.code).toBe(CLOSE_LEAVING);
  });

  it("does nothing as the page is hidden, and connects again at once as it is shown if the socket closed", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const { socket, statuses } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    setHidden(true);
    setHidden(false); // Visibility toggle while open is a no-op.
    expect([server.sockets.length, server.socket.readyState, server.socket.closedWith]).toEqual([1, 1, null]);
    // Drop while hidden and fail retries so backoff grows to 4s.
    setHidden(true);
    const accept = server.accept.bind(server);
    server.accept = (s) => s.drop();
    server.socket.drop(1006);
    await settle(1000);
    await settle(2000);
    expect(statuses.at(-1)?.text).toBe("Disconnected. Trying again in 4s…");
    server.accept = accept;
    // Becoming visible reconnects immediately and resets backoff.
    setHidden(false);
    await vi.advanceTimersByTimeAsync(0);
    expect(statuses.at(-1)?.state).toBe("connected");
    expect(server.sockets).toHaveLength(4);
    server.socket.drop(1006);
    await vi.advanceTimersByTimeAsync(0);
    expect(statuses.at(-1)?.text).toBe("Disconnected. Trying again in 1s…");
    socket.stop();
  });

  it("takes a socket closed under a hidden page as lost since it was hidden, and connects as it shows", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    server.motd = "Welcome.";
    const { socket, events } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    expect(events.map((e) => e.type)).toEqual(["system", "motd"]);
    setHidden(true);
    await settle(20_000);
    // Simulate iOS suspending the socket silently while hidden (server unaware).
    const gone = server.socket;
    gone.vanish();
    server.accept = greetingFirst(server.accept.bind(server)); // Greeting before resume is suppressed.
    setHidden(false);
    expect(server.sockets).toHaveLength(2); // Reconnects immediately without /api/me or backoff.
    await settle(GREETING);
    expect(server.socket.url).toBe(`ws://mock/ws?page=${PAGE}`); // Reconnect socket omits fresh=1.
    expect(events.slice(2)).toEqual([{ type: "resumed", missed: 0, dropped: 0, away: expect.any(Number) }]);
    const away = (events[2] as { away: number }).away;
    expect(away).toBeGreaterThanOrEqual(20_000);
    expect(away).toBeLessThan(21_000);
    gone.onclose?.({ code: 1006, reason: "" } as CloseEvent); // Stale close event from the replaced socket is ignored.
    await settle(DISCONNECTED_AFTER);
    expect(said(events)).toEqual(["Connected as Alice (#8)."]); // No "Disconnected." or duplicate greeting.
    expect(server.sockets).toHaveLength(2);
    socket.stop();
  });

  it("says Disconnected. as it shows a page hidden long with its socket closed, before a fresh greeting", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    server.motd = "Welcome.";
    const { socket, events } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    setHidden(true);
    await settle(DISCONNECTED_AFTER + 30_000);
    server.socket.vanish(true); // Server detects the drop and ends the session.
    setHidden(false);
    expect(said(events)).toEqual(["Connected as Alice (#8).", "Disconnected."]); // Emitted immediately when visible.
    await settle(GREETING);
    expect(said(events)).toEqual(["Connected as Alice (#8).", "Disconnected.", "Connected as Alice (#8)."]);
    expect(events.filter((e) => e.type === "motd")).toHaveLength(2);
    expect(events.some((e) => e.type === "resumed")).toBe(false);
    socket.stop();
  });

  it("takes a close just after the page shows as lost since it was hidden, and a later one as lost then", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    server.presenceGrace = true;
    const { socket, events } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    setHidden(true);
    await settle(30_000);
    setHidden(false); // Socket still reports open, so visibilitychange leaves it alone.
    expect(server.sockets).toHaveLength(1);
    await settle(2000);
    server.socket.drop(1006); // Delayed close event from an iOS background drop.
    await settle(1000); // Reconnects on the first retry after checking /api/me.
    expect(server.sockets).toHaveLength(2);
    const away = () => (events.filter((e) => e.type === "resumed").at(-1) as { away: number }).away;
    expect(away()).toBeGreaterThanOrEqual(33_000);
    expect(away()).toBeLessThan(34_000);
    // A close long after returning measures away time from the close itself.
    await settle(10_000);
    server.socket.drop(1006);
    await settle(1000);
    expect(server.sockets).toHaveLength(3);
    expect(away()).toBeGreaterThanOrEqual(1000);
    expect(away()).toBeLessThan(2000);
    expect(said(events)).toEqual(["Connected as Alice (#8)."]);
    socket.stop();
  });

  it("reads connected once a socket opened while a try was pending, and the pending try is forgotten", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const { socket, statuses } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    const accept = server.accept.bind(server);
    server.accept = (s) => s.drop();
    server.socket.drop(1006);
    await vi.advanceTimersByTimeAsync(0);
    expect(statuses.at(-1)).toEqual({ state: "disconnected", text: "Disconnected. Trying again in 1s…", retryIn: 1 });
    server.accept = accept;
    setHidden(false); // Visibility reconnect opens a new socket while a retry timer is pending.
    await vi.advanceTimersByTimeAsync(0);
    expect(statuses.at(-1)).toEqual({ state: "connected", text: "Connected" });
    await settle(60_000); // The cancelled retry timer must not open another socket.
    expect(server.sockets).toHaveLength(2);
    expect(statuses.at(-1)).toEqual({ state: "connected", text: "Connected" });
    socket.stop();
  });

  it("schedules no try from a drop whose question to /api/me is answered after another socket opened", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const { socket, statuses } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    // Hold the /api/me request open while the page wakes.
    let answer: () => void = () => {};
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) =>
      new Promise<Response>((done) => (answer = () => done(server.fetch(input, init)))),
    );
    server.socket.drop(1006);
    await vi.advanceTimersByTimeAsync(0);
    expect(statuses.at(-1)).toEqual({ state: "disconnected", text: "Disconnected" });
    setHidden(false); // Visibility handler opens a fresh socket.
    await vi.advanceTimersByTimeAsync(0);
    expect(statuses.at(-1)).toEqual({ state: "connected", text: "Connected" });
    answer(); // Late /api/me response from the old drop must not schedule a retry.
    await settle(60_000);
    expect(statuses.at(-1)).toEqual({ state: "connected", text: "Connected" });
    expect(server.sockets).toHaveLength(2);
    socket.stop();
  });

  it("sends the page's id on every socket, and says a page's first socket is its first, and no other", async () => {
    vi.useFakeTimers();
    expect(PAGE).toMatch(/^[0-9a-f]{32}$/); // Per-page 32-hex ID sent on every socket by default.
    const server = new MockServer({ loggedIn: "alice" });
    const { socket } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    server.socket.drop(1006);
    setHidden(false);
    await vi.advanceTimersByTimeAsync(0);
    expect(server.sockets.map((s) => s.url)).toEqual([`ws://mock/ws?page=${PAGE}&fresh=1`, `ws://mock/ws?page=${PAGE}`]);
    socket.stop();
    // Explicit page ID starts with fresh=1.
    const other = open(server, { page: "another-page" });
    await vi.advanceTimersByTimeAsync(0);
    expect(server.socket.url).toBe("ws://mock/ws?page=another-page&fresh=1");
    other.socket.stop();
  });

  it("stays closed as another page takes the player (4004), trying nothing at all, until it takes them back", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const { socket, events, statuses, kicked, replaced } = open(server, { page: "mine" });
    await vi.advanceTimersByTimeAsync(0);
    server.elsewhere(); // Another tab or device takes over the player.
    expect(replaced).toHaveBeenCalledExactlyOnceWith(ELSEWHERE);
    expect(said(events)).toEqual(["Connected as Alice (#8).", ELSEWHERE]);
    expect(statuses.at(-1)).toEqual({ state: "disconnected", text: "In another window" });
    // No automatic reconnect on timers, visibility, bfcache, online, or send, and no /api/me check.
    await settle(60_000);
    setHidden(true);
    setHidden(false);
    window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted: true }));
    window.dispatchEvent(new Event("online"));
    expect(socket.send("look")).toBe(false);
    await settle(60_000);
    expect([server.sockets.length, server.log, kicked.mock.calls.length]).toEqual([1, [], 0]);
    expect(statuses.at(-1)).toEqual({ state: "disconnected", text: "In another window" });
    expect(said(events)).toEqual(["Connected as Alice (#8).", ELSEWHERE]);

    // Explicit takeover reconnects with takeover=1 and receives a fresh greeting.
    socket.takeOver();
    await settle(GREETING);
    expect(server.socket.url).toBe("ws://mock/ws?page=mine&takeover=1");
    expect(statuses.at(-1)).toEqual({ state: "connected", text: "Connected" });
    expect(events.slice(2).map((e) => ("text" in e ? e.text : e.type))).toEqual([
      "Connected as Alice (#8).",
      "The First Room", // Room description sent after takeover.
      "A bare room. Anyone can @dig an exit from it.",
      "You see Merlin, a grey rock here.",
    ]);
    // Subsequent reconnects omit takeover=1.
    server.socket.drop(1006);
    await settle(1000);
    expect(server.socket.url).toBe("ws://mock/ws?page=mine");
    expect(replaced).toHaveBeenCalledOnce();
    socket.stop();
  });

  it("passes the player between two pages, each closed as the other takes them and taking them back", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const first = open(server, { page: "first" });
    await vi.advanceTimersByTimeAsync(0);
    const second = open(server, { page: "second" }); // Second tab's fresh socket takes over the player.
    await vi.advanceTimersByTimeAsync(0);
    expect(first.replaced).toHaveBeenCalledExactlyOnceWith(ELSEWHERE);
    expect(first.statuses.at(-1)?.text).toBe("In another window");
    expect(second.statuses.at(-1)?.text).toBe("Connected");
    expect(server.sockets.map((s) => s.readyState)).toEqual([MockSocket.CLOSED, MockSocket.OPEN]);
    first.socket.takeOver();
    await vi.advanceTimersByTimeAsync(0);
    expect(second.replaced).toHaveBeenCalledExactlyOnceWith(ELSEWHERE);
    expect([first.statuses.at(-1)?.text, second.statuses.at(-1)?.text]).toEqual(["Connected", "In another window"]);
    first.socket.stop();
    second.socket.stop();
  });

  it("is refused as another page took the player while its socket was lost, and stays closed", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    server.presenceGrace = true;
    const { socket, events, statuses, replaced } = open(server, { page: "hidden" });
    await vi.advanceTimersByTimeAsync(0);
    server.socket.drop(1006); // Tab drops while presence grace is active.
    server.elsewhere(); // Another tab takes over in the meantime.
    await settle(1000); // Reconnect attempt is rejected so a background tab cannot steal the active session.
    expect(server.sockets).toHaveLength(2);
    expect(server.socket.closedWith).toBeNull(); // Server closed it with 4004, not the client.
    expect(replaced).toHaveBeenCalledExactlyOnceWith(ELSEWHERE);
    expect(statuses.at(-1)).toEqual({ state: "disconnected", text: "In another window" });
    await settle(60_000);
    expect(server.sockets).toHaveLength(2);
    expect(said(events)).toEqual(["Connected as Alice (#8).", ELSEWHERE]);
    expect(CLOSE_REPLACED).toBe(4004);
    socket.stop();
  });

  it("leaves a socket that is opening as it is, and takes one closed but not said so yet as closed", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const accept = server.accept.bind(server);
    server.accept = () => {}; // Keep the WebSocket in CONNECTING state.
    const { socket, statuses } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    setHidden(false);
    expect(server.sockets).toHaveLength(1); // Do not replace a socket that is still connecting.
    server.accept = accept;
    accept(server.socket);
    expect(statuses.at(-1)?.state).toBe("connected");
    server.socket.readyState = MockSocket.CLOSED; // Socket closed silently without firing onclose.
    setHidden(false);
    await vi.advanceTimersByTimeAsync(0);
    expect(server.sockets).toHaveLength(2);
    expect(statuses.at(-1)?.state).toBe("connected");
    socket.stop();
  });

  it("stops when the session has ended", async () => {
    vi.useFakeTimers();
    const server = new MockServer({ loggedIn: "alice" });
    const { loggedOut } = open(server);
    await vi.advanceTimersByTimeAsync(0);
    server.session = null;
    server.socket.drop();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(loggedOut).toHaveBeenCalledOnce();
    expect(server.sockets).toHaveLength(1);
  });
});

describe("room text lines", () => {
  it("skips a text line tagged kind room, or examine, which a card replaces", () => {
    expect(parseEvent(JSON.stringify({ type: "text", kind: "room", text: "The First Room" }))).toBeNull();
    expect(parseEvent(JSON.stringify({ type: "text", kind: "examine", text: "Polly (#12)" }))).toBeNull();
    expect(parseEvent(JSON.stringify({ type: "text", text: 'Alice says, "hi"' }))).toEqual({
      type: "text",
      text: 'Alice says, "hi"',
    });
  });
});

describe("a room's card", () => {
  const room = { id: 7, name: "The First Room", kind: "room" };
  const bob = { id: 22, name: "Bob", kind: "player" };

  it("reads a text event of kind room whose first line is a room alone as a card of that room", () => {
    const parts = [room, "\nA bare room.\n", { ...bob, status: "idle" }, " is here."];
    const text = "The First Room\nA bare room.\nBob is here.";
    const via = [{ id: 24, name: "vex" }];
    expect(parseEvent({ type: "text", kind: "room", run: 4, via, text, parts })).toEqual({
      type: "card",
      room: 7,
      text,
      parts: [room, "\nA bare room.\n", { ...bob, status: "idle" }, " is here."],
      run: 4,
      via,
    });
    expect(parseEvent({ type: "text", kind: "room", text: "The First Room", parts: [room] })).toEqual({
      type: "card",
      room: 7,
      text: "The First Room",
      parts: [room],
    });
  });

  it("reads no card where the first line is no room's name alone, as a world at core 25 tells its lines", () => {
    const lines = [
      ["The First Room"], // Plain text without an object part.
      [room, " is through the arch."], // Room part followed by text on the first line.
      [{ ...room, words: "The way back" }, "\nis north."], // Link with custom display words.
      [bob, "\nThe First Room"], // Player part instead of a room.
      ["You see ", room, " here."],
    ];
    for (const parts of lines) {
      const shown = (p: string | { name: string; words?: string }) => (typeof p === "string" ? p : (p.words ?? p.name));
      const text = parts.map(shown).join("");
      expect(parseEvent({ type: "text", kind: "room", text, parts }), text).toBeNull();
    }
    // Mismatched text and parts are rejected.
    expect(parseEvent({ type: "text", kind: "room", text: "The Vault", parts: [room] })).toBeNull();
  });

  it("keeps a player's status on a card alone, and one this client knows", () => {
    const partsOf = (event: WorldEvent | null) => (event as unknown as { parts: unknown[] }).parts;
    const told = { text: "The First Room\nBob is here.", parts: [room, "\n", { ...bob, status: "away" }, " is here."] };
    expect(partsOf(parseEvent({ type: "text", kind: "room", ...told }))[2]).toEqual({ ...bob, status: "away" });
    // Non-card events strip player status.
    expect(partsOf(parseEvent({ type: "text", run: 3, ...told }))[2]).toEqual(bob);
    expect(partsOf(parseEvent({ type: "error", ...told }))[2]).toEqual(bob);
    // Unknown statuses and statuses on non-players or links are stripped.
    const doll = { id: 9, name: "a doll", kind: "thing" };
    const odd = [room, "\n", { ...bob, status: "dozing" }, " and ", { ...doll, status: "online" }];
    const read = partsOf(parseEvent({ type: "text", kind: "room", text: "The First Room\nBob and a doll", parts: odd }));
    expect([read[2], read[4]]).toEqual([bob, doll]);
    const linked = [room, "\n", { ...bob, words: "The keeper", status: "online" }];
    const keeper = parseEvent({ type: "text", kind: "room", text: "The First Room\nThe keeper", parts: linked });
    expect(partsOf(keeper)[2]).toEqual({ ...bob, words: "The keeper" });
  });
});
