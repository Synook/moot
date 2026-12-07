// Tests Tab completion for possessives, pronoun possessives, person/player slots, and addressed orders.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { AN_ORDER, namesWhom, possessive, slotsAt, suggestions, thingSpan } from "../../commands";
import { ALICE, CHATTERBOX, MERLIN, THING, type MockServer } from "../../mock/server";
import {
  playersOf,
  possessivesOf,
  thingsInReach,
  type OfferedCommand,
  type SlotKind,
  type ThingInReach,
} from "../../moot";
import { commandsAsked, make, mockServer, sent, startIn } from "../../test/helpers";

const thing = (id: number, name: string, where: ThingInReach["where"], aliases: string[] = []): ThingInReach => ({
  id,
  name,
  aliases,
  where,
});
const alice = thing(ALICE, "Alice", "player");
const bob = { ...thing(23, "Bob", "player"), orders: true };
const ann = { ...thing(24, "Ann Lee", "player"), orders: true };
const box = thing(30, "a tin box", "here", ["box"]);
const rock = thing(31, "a grey rock", "here");
const robot = { ...thing(32, "a brass robot", "here", ["robot"]), orders: true };
const hat: ThingInReach = { ...thing(40, "a red hat", "carried"), in: bob.id };
const scarf: ThingInReach = { ...thing(41, "a blue scarf", "carried", ["scarf"]), in: ann.id };
const listed = [alice, box, bob, ann, rock, robot, hat, scarf];
const texts = (span: ReturnType<typeof thingSpan>) => span?.matches.map((m) => [m.text, m.thing.id]) ?? null;

/** Build a mock room command with optional slot types. */
const offered = (pattern: string, slots?: Record<string, SlotKind>): OfferedCommand => ({
  pattern,
  object: { id: 6, name: "The First Room" },
  scope: "room",
  description: "",
  ...(slots ? { slots } : {}),
});

describe("thingsInReach", () => {
  it("keeps what another person carries, with the person, and whether a thing takes an order", () => {
    expect(
      thingsInReach([
        { id: 23, name: "Bob", aliases: [], where: "player", orders: true },
        { id: 40, name: "a red hat", aliases: ["hat"], where: "carried", in: 23 },
        { id: 41, name: "a lost hat", aliases: [], where: "carried" }, // Missing carrier ID: omitted.
        { id: 42, name: "a rock", aliases: [], where: "here", orders: "yes" }, // Non-boolean `orders`: ignored.
      ]),
    ).toEqual([
      { id: 23, name: "Bob", aliases: [], where: "player", orders: true },
      { id: 40, name: "a red hat", aliases: ["hat"], where: "carried", in: 23 },
      { id: 42, name: "a rock", aliases: [], where: "here" },
    ]);
  });
});

describe("possessive", () => {
  it("reads a name that ends in 's, or s', a curly apostrophe as a straight one", () => {
    expect(possessive("Bob's")).toBe("Bob");
    expect(possessive("James'")).toBe("James");
    expect(possessive("Bob’s")).toBe("Bob");
    expect(possessive("O’Brien’s")).toBe("O'Brien");
    expect(possessive("'s")).toBeNull();
    expect(possessive("Bob")).toBeNull();
  });
});

describe("thingSpan after a possessive", () => {
  it("completes what the person carries, with no article, and nothing of theirs elsewhere", () => {
    expect(thingSpan(listed, "look Bob's h", 12)).toMatchObject({ start: 11, end: 12 });
    expect(texts(thingSpan(listed, "look Bob's h", 12))).toEqual([["red hat", 40]]);
    expect(texts(thingSpan(listed, "look Bob's ", 11))).toEqual([["red hat", 40]]); // Immediately after space.
    expect(texts(thingSpan(listed, "look bob's red h", 16))).toEqual([["red hat", 40]]); // Multi-word prefix.
    expect(texts(thingSpan(listed, "take Ann Lee's sc", 17))).toEqual([["scarf", 41]]); // Two-word owner name.
    expect(texts(thingSpan(listed, "take ann's sc", 13))).toEqual([["scarf", 41]]); // Owner prefix.
    // Carried items only complete after their owner's possessive.
    expect(thingSpan(listed, "look red h", 10)).toBeNull();
    expect(thingSpan(listed, "look Bob's sc", 13)).toBeNull(); // Carried by Ann, not Bob.
    // Subsequent slots after a possessive argument complete normally.
    expect(texts(thingSpan(listed, "put Bob's hat in ti", 19))).toEqual([["tin box", 30]]);
  });

  it("reads a phone's curly apostrophe as a straight one, in the name before it too", () => {
    expect(texts(thingSpan(listed, "look Bob’s h", 12))).toEqual([["red hat", 40]]);
    expect(texts(thingSpan(listed, "look bob’s ", 11))).toEqual([["red hat", 40]]);
    const obrien = thing(25, "O'Brien", "player");
    const tweed: ThingInReach = { ...thing(42, "a tweed cap", "carried"), in: obrien.id };
    expect(texts(thingSpan([...listed, obrien, tweed], "look O’Brien’s c", 17))).toEqual([["tweed cap", 42]]);
  });
});

describe("possessivesOf", () => {
  it("keeps whom his, her and their name, each a number, and nothing else", () => {
    expect(possessivesOf({ his: 23, her: 24, their: 25 })).toEqual({ his: 23, her: 24, their: 25 });
    expect(possessivesOf({ his: "23", its: 26, their: null, constructor: 27 })).toEqual({});
    expect(possessivesOf(undefined)).toEqual({}); // Older server without possessives.
    expect(possessivesOf([23])).toEqual({});
  });
});

describe("thingSpan after his, her or their", () => {
  const whom = { his: bob.id, her: ann.id };

  it("completes what the person each names carries, as after their possessive", () => {
    expect(thingSpan(listed, "look his h", 10, [], whom)).toMatchObject({ start: 9, end: 10 });
    expect(texts(thingSpan(listed, "look his h", 10, [], whom))).toEqual([["red hat", 40]]);
    expect(texts(thingSpan(listed, "look His red h", 14, [], whom))).toEqual([["red hat", 40]]); // Case-insensitive.
    expect(texts(thingSpan(listed, "look her sc", 11, [], whom))).toEqual([["scarf", 41]]);
    expect(texts(thingSpan(listed, "look her ", 9, [], whom))).toEqual([["blue scarf", 41]]); // Immediately after space.
    expect(texts(thingSpan(listed, "look at her sc", 14, [], whom))).toEqual([["scarf", 41]]);
    expect(texts(thingSpan(listed, "look their sc", 13, [], { their: ann.id }))).toEqual([["scarf", 41]]);
    expect(thingSpan(listed, "look her h", 10, [], whom)).toBeNull(); // Bob's hat, not Ann's.
    // Subsequent slots after a pronoun possessive complete normally.
    expect(texts(thingSpan(listed, "put his hat in ti", 17, [], whom))).toEqual([["tin box", 30]]);
  });

  it("completes nothing someone carries where the server says it names nobody now", () => {
    // Unbound pronoun completes nothing.
    expect(thingSpan(listed, "look their h", 12, [], whom)).toBeNull();
    expect(thingSpan(listed, "look his h", 10)).toBeNull(); // Older server without possessives.
    // Bare pronoun or unmatched prefix completes nothing.
    expect(thingSpan(listed, "look at her", 11, [], whom)).toBeNull();
    expect(thingSpan(listed, "look her z", 10, [], whom)).toBeNull();
  });
});

describe("thingSpan in a person slot", () => {
  const commands = [
    offered("say <text...>", { text: "text" }),
    offered("say to <person> <text...>", { person: "person", text: "text" }),
    offered("poke <thing> with <tool>", { thing: "thing", tool: "thing" }),
    offered("hug <person>", { person: "person" }),
  ];

  it("knows which slots the word at the end of the line may be in", () => {
    expect(slotsAt("say to <person> <text...>", "say to bo")).toEqual(["person"]);
    expect(slotsAt("say to <person> <text...>", "say to ann l").sort()).toEqual(["person", "text"]);
    expect(slotsAt("say to <person> <text...>", "say to ")).toEqual(["person"]);
    expect(slotsAt("say to <person> <text...>", "say t")).toEqual([]); // Partial literal keyword.
    expect(slotsAt("say <text...>", "say to bo")).toEqual(["text"]);
    expect(slotsAt("say to <person> <text...>", "sa")).toEqual([]); // Command word.
    expect(namesWhom(commands, "say to bo")).toEqual({ people: true, players: false });
    expect(namesWhom(commands, "hug b")).toEqual({ people: true, players: false });
    expect(namesWhom(commands, "poke b")).toBeNull();
    expect(namesWhom(commands, "say hello")).toBeNull(); // Free-text slot only.
  });

  it("completes people alone where every command that fits takes a person or words there", () => {
    expect(texts(thingSpan(listed, "say to bo", 9, commands))).toEqual([["Bob", 23]]);
    expect(texts(thingSpan(listed, "say to ann l", 12, commands))).toEqual([["Ann Lee", 24]]);
    expect(texts(thingSpan(listed, "hug b", 5, commands))).toEqual([["Bob", 23]]);
    // Thing slots and servers without slot metadata still complete all objects.
    const every = [
      ["box", 30],
      ["Bob", 23],
      ["brass robot", 32], // Substring match inserted without its leading article.
    ];
    expect(texts(thingSpan(listed, "poke bo", 7, commands))).toEqual(every);
    const older = commands.map(({ slots: _slots, ...c }) => c);
    expect(texts(thingSpan(listed, "say to bo", 9, older))).toEqual(every);
  });
});

describe("thingSpan in a player slot", () => {
  const commands = [
    offered("page <person> <text...>", { person: "player", text: "text" }),
    offered("@join <person>", { person: "text" }), // Free-text slot accepts any object or prefix.
    offered("say to <person> <text...>", { person: "person", text: "text" }),
  ];
  // Connected players from GET /api/commands, including invalid entries to filter out.
  const online = playersOf([
    { id: ALICE, name: "Alice" },
    { id: 23, name: "Bob" },
    { id: 26, name: "Bonnie Lee" },
    { id: 27, name: "" }, // Empty name: omitted.
    { name: "Zed" }, // Missing ID: omitted.
  ]);

  it("reads the players the server lists, each a person", () => {
    expect(online).toEqual([
      { id: ALICE, name: "Alice", aliases: [], where: "player" },
      { id: 23, name: "Bob", aliases: [], where: "player" },
      { id: 26, name: "Bonnie Lee", aliases: [], where: "player" },
    ]);
    expect(playersOf(undefined)).toEqual([]); // Older server without online player list.
  });

  it("completes the names of the players connected, wherever they are, and no thing", () => {
    expect(namesWhom(commands, "page bo")).toEqual({ people: false, players: true });
    expect(texts(thingSpan(listed, "page bo", 7, commands, {}, online))).toEqual([
      ["Bob", 23],
      ["Bonnie Lee", 26],
    ]);
    expect(texts(thingSpan(listed, "page bonnie l", 13, commands, {}, online))).toEqual([["Bonnie Lee", 26]]);
    expect(texts(thingSpan(listed, "page ", 5, commands, {}, online))?.map(([text]) => text)).toEqual([
      "Alice",
      "Bob",
      "Bonnie Lee",
    ]);
    // Offline players and non-player objects are excluded from player slots.
    expect(thingSpan(listed, "page an", 7, commands, {}, online)).toBeNull();
    expect(thingSpan(listed, "page ro", 7, commands, {}, online)).toBeNull();
    // Empty online list yields no completions.
    expect(thingSpan(listed, "page bo", 7, commands, {}, [])).toBeNull();
    // `@join` uses a text slot, so regular object completion still applies.
    expect(texts(thingSpan(listed, "@join ro", 8, commands, {}, online))).toEqual([
      ["robot", 32],
      ["grey rock", 31],
    ]);
  });
});

describe("an order's name on the first word", () => {
  it("offers Bob, for one that takes orders, after the commands that fit, and nothing past the first word", () => {
    const commands = [offered("boo <text...>", { text: "text" })];
    const rows = suggestions(commands, "Bo", false, listed);
    expect(rows.map((r) => [r.word, r.from, r.order ?? null])).toEqual([
      ["boo", "The First Room", null],
      ["Bob,", AN_ORDER, 23],
    ]);
    expect(rows[1]).toMatchObject({ pattern: "Bob, <text...>", hint: "", description: "Say something to Bob." });
    expect(suggestions([], "rob", false, listed).map((r) => [r.word, r.description])).toEqual([
      ["robot,", "Give a brass robot an order."], // Matches alias.
    ]);
    expect(suggestions([], "ro", false, listed).map((r) => r.word)).toEqual(["robot,"]); // Excludes non-orderable rock.
    expect(suggestions([], "Bob ", false, listed)).toEqual([]); // Ignored after first word.
    expect(suggestions([], "@bo", true, listed)).toEqual([]); // Ignored on `@` commands.
    expect(suggestions([], "al", false, listed)).toEqual([]); // Excludes the current player.
  });
});

/** Render the app as Alice with Merlin (carrying a red hat) and Zelda in the room. */
async function connectedConsole(change?: (server: MockServer) => void) {
  startIn("play");
  const server = mockServer({ loggedIn: "alice", roomEvents: true });
  const hat = make(server, { parent: THING, name: "a red hat", where: "here" });
  server.obj(hat.id).location = MERLIN;
  make(server, { parent: CHATTERBOX, name: "Zelda", where: "here" });
  change?.(server);
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  await commandsAsked(server);
  const input = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
  return { server, input, hat: hat.id };
}

describe("CommandLine, Tab with people", () => {
  it("completes a connected player's name after page, and no one offline", async () => {
    const { server, input } = await connectedConsole((s) => s.statuses.set(MERLIN, "online"));
    await userEvent.type(input, "page mer");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("page Merlin");
    await userEvent.type(input, " hello{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "page Merlin hello" });
    // Offline players are excluded after command list refresh.
    server.statuses.set(MERLIN, "offline");
    const asked = sent(server, "GET", "/api/commands").length;
    await userEvent.type(input, "look{Enter}");
    await waitFor(() => expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(asked));
    await userEvent.type(input, "page mer");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("page mer");
  });

  it("completes what someone here carries after their possessive, a curly apostrophe too", async () => {
    const { server, input } = await connectedConsole();
    await userEvent.type(input, "look Merlin's h");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("look Merlin's red hat");
    await userEvent.keyboard("{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "look Merlin's red hat" });
    await userEvent.type(input, "look merlin’s ");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("look merlin’s red hat");
    // Carried items do not complete without a possessive.
    await userEvent.clear(input);
    await userEvent.type(input, "look red ha");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("look red ha");
  });

  it("completes what he carries after his, once a line of the player's named him", async () => {
    const he = (server: MockServer) => {
      server.obj(MERLIN).props.pronouns = { value: "he", owner: MERLIN, perms: "rc", defines: false };
    };
    const { server, input } = await connectedConsole(he);
    await userEvent.type(input, "look his h");
    await userEvent.keyboard("{Tab}");
    expect(input.value).not.toContain("red hat"); // `his` is unbound until Merlin is referenced.
    await userEvent.clear(input);
    const asked = sent(server, "GET", "/api/commands").length;
    await userEvent.type(input, "@examine Merlin{Enter}");
    await waitFor(() => expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(asked));
    await userEvent.type(input, "look his h");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("look his red hat");
  });

  it("completes nothing after their while them names a thing", async () => {
    const { server, input } = await connectedConsole(); // Merlin uses "they" pronouns.
    const asked = sent(server, "GET", "/api/commands").length;
    await userEvent.type(input, "@examine Merlin{Enter}");
    await waitFor(() => expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(asked));
    await userEvent.type(input, "look their h");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("look their red hat");
    await userEvent.clear(input);
    const again = sent(server, "GET", "/api/commands").length;
    await userEvent.type(input, "@examine Zelda{Enter}"); // Non-person target updates `them` and clears `their`.
    await waitFor(() => expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(again));
    await userEvent.type(input, "look their h");
    await userEvent.keyboard("{Tab}");
    expect(input.value).not.toContain("red hat");
  });

  it("completes an order's name on the first word, to the name and a comma", async () => {
    const { server, input } = await connectedConsole();
    await userEvent.type(input, "Mer");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("Merlin, ");
    expect(screen.queryByRole("listbox", { name: "Commands" })).toBeNull();
    await userEvent.type(input, "hello");
    await userEvent.keyboard("{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "Merlin, hello" });
    // Non-orderable objects do not complete as addressed orders.
    await userEvent.type(input, "Ze");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("Ze");
  });
});
