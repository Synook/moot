// Tests Tab completion of in-reach objects after the command word, cycling matches, and location labels.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { matchThings, thingSpan } from "../../commands";
import { ALICE, CHATTERBOX, FIRST_ROOM, MERLIN, PET, ROCK, THING, type MockServer } from "../../mock/server";
import type { ThingInReach } from "../../moot";
import { commandsAsked, make, mockServer, sent, startIn } from "../../test/helpers";

const thing = (id: number, name: string, where: ThingInReach["where"], aliases: string[] = []): ThingInReach => ({
  id,
  name,
  aliases,
  where,
});
const alice = thing(ALICE, "Alice", "player");
const rock = thing(ROCK, "a grey rock", "here");
const polly = thing(20, "Polly", "here", ["parrot", "bird"]);
const plant = thing(21, "a potted plant", "held");
const gate = thing(22, "a garden gate", "exit", ["north", "n"]);
const reach = [alice, plant, rock, polly, gate];
const texts = (found: ReturnType<typeof matchThings>) => found.map((m) => [m.text, m.thing.id]);

describe("matchThings", () => {
  it("fits a name or an alias that starts with what is typed, then one that has it anywhere, ignoring case", () => {
    // Leading articles are stripped before matching, preserving input order for prefix ties.
    expect(texts(matchThings(reach, "p"))).toEqual([
      ["potted plant", 21],
      ["Polly", 20],
    ]);
    expect(texts(matchThings(reach, "POL"))).toEqual([["Polly", 20]]);
    expect(texts(matchThings(reach, "par"))).toEqual([["parrot", 20]]); // Matched alias.
    expect(texts(matchThings(reach, "rock"))).toEqual([["grey rock", ROCK]]); // Substring match of multi-word name.
    expect(texts(matchThings(reach, "a  grey"))).toEqual([["grey rock", ROCK]]);
    expect(texts(matchThings(reach, "zz"))).toEqual([]);
    // Each thing appears once using its first matching name/alias; prefix matches precede substring matches.
    expect(texts(matchThings(reach, "n"))).toEqual([
      ["north", 22], // Prefix match.
      ["potted plant", 21], // Substring match.
    ]);
    expect(matchThings(reach, "").map((m) => m.thing)).toEqual(reach);
  });
});

describe("thingSpan", () => {
  it("completes no thing on the command word, nor with none in reach", () => {
    expect(thingSpan(reach, "ge", 2)).toBeNull();
    expect(thingSpan(reach, "get", 3)).toBeNull();
    expect(thingSpan([], "get po", 6)).toBeNull();
    expect(thingSpan(reach, "get zz", 6)).toBeNull();
  });

  it("completes the word at the caret, after a command word, plain or @", () => {
    expect(thingSpan(reach, "get po", 6)).toMatchObject({ start: 4, end: 6 });
    expect(thingSpan(reach, "@examine po", 11)).toMatchObject({ start: 9, end: 11 });
    expect(texts(thingSpan(reach, "get po", 6)!.matches)).toEqual([["potted plant", 21], ["Polly", 20]]);
    // Mid-word caret replaces the entire word while preserving surrounding text.
    expect(thingSpan(reach, "put pol in box", 6)).toMatchObject({ start: 4, end: 7 });
    expect(thingSpan(reach, '"hi po', 6)).toMatchObject({ start: 4, end: 6 }); // After punctuation command `"`.
  });

  it("starts as far back as the words typed start a name, so that a name of several words completes whole", () => {
    expect(thingSpan(reach, "get a grey r", 12)).toMatchObject({ start: 4, end: 12 });
    expect(texts(thingSpan(reach, "get a grey r", 12)!.matches)).toEqual([["grey rock", ROCK]]);
    // "at gr" does not start a name, so span begins at "gr".
    expect(thingSpan(reach, "look at gr", 10)).toMatchObject({ start: 8, end: 10 });
    expect(texts(thingSpan(reach, "look at gr", 10)!.matches)).toEqual([["grey rock", ROCK]]);
  });

  it("completes the person after say to, a word after the command word as any, a name of several words whole", () => {
    const bob = thing(23, "Bob", "player");
    const ann = thing(24, "Ann Lee", "player");
    const here = [...reach, bob, ann];
    expect(thingSpan(here, "say to bo", 9)).toMatchObject({ start: 7, end: 9 });
    expect(texts(thingSpan(here, "say to bo", 9)!.matches)).toEqual([["Bob", 23]]);
    expect(thingSpan(here, "say to ann l", 12)).toMatchObject({ start: 7, end: 12 });
    expect(texts(thingSpan(here, "say to ann l", 12)!.matches)).toEqual([["Ann Lee", 24]]);
  });

  it("fits every thing, in order, just after a space", () => {
    const span = thingSpan(reach, "get ", 4)!;
    expect(span).toMatchObject({ start: 4, end: 4 });
    expect(span.matches.map((m) => m.thing)).toEqual(reach);
  });

  it("completes each thing of a list, the word at the caret, after all, but, and or a comma", () => {
    expect(thingSpan(reach, "take rock and po", 16)).toMatchObject({ start: 14, end: 16 });
    expect(texts(thingSpan(reach, "take rock and po", 16)!.matches)).toEqual([["potted plant", 21], ["Polly", 20]]);
    expect(texts(thingSpan(reach, "take all but gr", 15)!.matches)).toEqual([["grey rock", ROCK]]);
    expect(texts(thingSpan(reach, "take rock, par", 14)!.matches)).toEqual([["parrot", 20]]);
    expect(texts(thingSpan(reach, "give rock and pl", 16)!.matches)).toEqual([["potted plant", 21]]);
  });
});

describe("a thing inside another", () => {
  // Nested containers (`desk` -> `note`, `box` -> `ring`) appear after direct in-reach objects.
  const desk = thing(30, "a wooden desk", "here", ["desk"]);
  const note: ThingInReach = { ...thing(31, "a note", "inside"), in: desk.id };
  const box: ThingInReach = { ...thing(32, "a tin box", "inside", ["box"]), in: desk.id };
  const ring: ThingInReach = { ...thing(33, "a ring", "inside"), in: box.id };
  const listed = [...reach, desk, note, box, ring];

  it("completes to its name with where it is, as a command names it, after what is in reach", () => {
    // Strip leading articles on each segment of the container chain.
    expect(texts(matchThings(listed, "no"))).toEqual([
      ["north", 22], // Direct in-reach match first.
      ["note in wooden desk", 31],
    ]);
    expect(texts(matchThings(listed, "ring"))).toEqual([["ring in tin box in wooden desk", 33]]);
    expect(texts(matchThings(listed, "box"))).toEqual([["box in wooden desk", 32]]); // Matched alias.
    expect(texts(thingSpan(listed, "read no", 7)!.matches)).toEqual([
      ["north", 22],
      ["note in wooden desk", 31],
    ]);
    // If the container is missing from the list, fall back to the bare item name.
    expect(texts(matchThings([note], "note"))).toEqual([["note", 31]]);
  });
});

/** Render the app as Alice with Polly in the room and a potted plant in inventory. */
async function connectedConsole(change?: (server: MockServer) => void) {
  startIn("play");
  const server = mockServer({ loggedIn: "alice", roomEvents: true });
  const made = make(server, { parent: CHATTERBOX, name: "Polly", where: "here" });
  server.obj(made.id).props.aliases = { value: ["parrot"], owner: ALICE, perms: "rc", defines: false };
  const plant = make(server, { parent: PET, name: "a potted plant", where: "inventory" });
  change?.(server);
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  await commandsAsked(server);
  const input = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
  return { server, log, input, polly: made.id, plant: plant.id };
}

const popup = () => screen.queryByRole("listbox", { name: "Things in reach" });
const rows = () =>
  within(popup()!)
    .getAllByRole("option")
    .map((o) => Array.from(o.children).map((c) => c.textContent));
const chosen = () =>
  within(popup()!)
    .getAllByRole("option")
    .findIndex((o) => o.getAttribute("aria-selected") === "true");

describe("CommandLine, Tab after the command word", () => {
  it("completes a thing at once where one alone fits, a name of several words whole", async () => {
    const { server, input } = await connectedConsole();
    await userEvent.type(input, "get Pol");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("get Polly");
    expect([input.selectionStart, input.selectionEnd]).toEqual([9, 9]);
    expect(popup()).toBeNull();
    expect(document.activeElement).toBe(input);
    await userEvent.keyboard("{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "get Polly" });

    await userEvent.type(input, "look at roc");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("look at grey rock"); // Substring match inserted without its leading article.
    await userEvent.clear(input);
    await userEvent.type(input, "look at a grey r");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("look at grey rock"); // Multi-word prefix including leading article.
    await userEvent.clear(input);
    await userEvent.type(input, "get parr");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("get parrot"); // Matched alias.
  });

  it("lists the things that fit, with where each is, and goes round them on Tab, Shift+Tab, Down and Up", async () => {
    const { input, polly, plant } = await connectedConsole();
    await userEvent.type(input, "get p");
    expect(popup()).toBeNull(); // Popup does not open until Tab is pressed.
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("get potted plant");
    // Distinct names show only name and location (no disambiguating `#id`).
    expect(rows()).toEqual([
      ["a potted plant", "held"],
      ["Polly", "here"],
    ]);
    expect([polly, plant].every(Boolean)).toBe(true);
    expect(chosen()).toBe(0);
    expect(input.getAttribute("aria-controls")).toBe(popup()!.id);
    expect(input.getAttribute("aria-activedescendant")).toBe(within(popup()!).getAllByRole("option")[0].id);
    await userEvent.keyboard("{Tab}");
    expect([input.value, chosen()]).toEqual(["get Polly", 1]);
    expect(input.selectionStart).toBe("get Polly".length);
    await userEvent.keyboard("{Tab}");
    expect([input.value, chosen()]).toEqual(["get potted plant", 0]); // Wraps around to first match.
    await userEvent.keyboard("{Shift>}{Tab}{/Shift}");
    expect([input.value, chosen()]).toEqual(["get Polly", 1]);
    await userEvent.keyboard("{ArrowUp}");
    expect([input.value, chosen()]).toEqual(["get potted plant", 0]);
    await userEvent.keyboard("{ArrowDown}");
    expect([input.value, chosen()]).toEqual(["get Polly", 1]);
    expect(document.activeElement).toBe(input);
  });

  it("completes a thing inside another that shows what it holds by where it is, and nothing in one that does not", async () => {
    let desk = 0;
    const { server, input } = await connectedConsole((s) => {
      desk = make(s, { parent: THING, name: "a wooden desk", where: "here" }).id;
      s.obj(ROCK).location = desk;
    });
    await userEvent.type(input, "take gre");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("take gre"); // Desk does not expose contents yet.
    server.obj(desk).props.shows_contents = { value: true, owner: ALICE, perms: "rc", defines: true };
    await userEvent.clear(input);
    const asked = sent(server, "GET", "/api/commands").length;
    await userEvent.type(input, "look{Enter}"); // Submitting a command refreshes the command list.
    await waitFor(() => expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(asked));
    await userEvent.type(input, "take gre");
    await userEvent.keyboard("{Tab}");
    await waitFor(() => expect(input.value).toBe("take grey rock in wooden desk"));
    await userEvent.keyboard("{Enter}");
    expect(server.obj(ROCK).location).toBe(ALICE);
  });

  it("offers no thing a look leaves out, but one of anyone else's that is hidden in the room's owner's room", async () => {
    let mine = 0;
    const { server, input } = await connectedConsole((s) => {
      // Merlin's hidden rock is omitted from completion; Alice's non-obvious pebble cannot hide in Merlin's room.
      s.obj(ROCK).props.obvious = { value: false, owner: MERLIN, perms: "rc", defines: true };
      mine = make(s, { parent: THING, name: "a grey pebble", where: "here" }).id;
      s.obj(mine).props.obvious = { value: false, owner: ALICE, perms: "rc", defines: true };
    });
    await userEvent.type(input, "take gre");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("take grey pebble");
    expect(server.obj(ROCK).location).toBe(FIRST_ROOM); // Still present in the room if named directly.
  });

  it("says where each thing is: held, here, a way out, or the player, who comes last", async () => {
    const { server, input } = await connectedConsole();
    await userEvent.type(input, "@examine ");
    await userEvent.keyboard("{Tab}"); // Empty prefix lists all in-reach targets.
    expect(rows()).toEqual([
      ["a potted plant", "held"],
      ["The First Room", "here"],
      ["Merlin", "player"],
      ["a grey rock", "here"],
      ["Polly", "here"],
      ["a garden gate", "exit"],
      ["Alice", "you"],
    ]);
    expect(input.value).toBe("@examine potted plant");
    // Alias matches include the canonical object name as a note.
    await userEvent.clear(input);
    await userEvent.type(input, "get r");
    await userEvent.keyboard("{Tab}");
    expect(rows()).toEqual([
      ["The First Room", "here"],
      ["Merlin", "player"],
      ["a grey rock", "here"],
      ["parrot", "here", "Polly"],
      ["a garden gate", "exit"],
    ]);
    // Duplicate display names include `#id` notes to disambiguate them.
    const twin = make(server, { parent: PET, name: "a grey rock", where: "inventory" });
    await userEvent.clear(input);
    await userEvent.type(input, "look{Enter}");
    await waitFor(async () => {
      await userEvent.clear(input);
      await userEvent.type(input, "get gr");
      await userEvent.keyboard("{Tab}");
      expect(rows()).toEqual([
        ["a grey rock", "held", `#${twin.id}`],
        ["a grey rock", "here", `#${ROCK}`],
      ]);
    });
    expect([FIRST_ROOM, MERLIN].every(Boolean)).toBe(true);
  });

  it("sends the line as it is on Enter, keeps it on Escape, and ends on typing or a click", async () => {
    const { server, input } = await connectedConsole();
    await userEvent.type(input, "get p");
    await userEvent.keyboard("{Tab}{Tab}");
    await userEvent.keyboard("{Escape}");
    expect(popup()).toBeNull();
    expect(input.value).toBe("get Polly"); // First Escape keeps the completed text.
    await userEvent.keyboard("{Escape}");
    expect(input.value).toBe(""); // Second Escape clears the input.

    await userEvent.type(input, "get p");
    await userEvent.keyboard("{Tab}");
    await userEvent.type(input, "!");
    expect(popup()).toBeNull(); // Typing exits the completion cycle.
    expect(input.value).toBe("get potted plant!");
    await userEvent.clear(input);

    await userEvent.type(input, "get p");
    await userEvent.keyboard("{Tab}");
    await userEvent.click(within(popup()!).getByRole("option", { name: /^Polly/ }));
    expect(popup()).toBeNull();
    expect(input.value).toBe("get Polly");
    expect(document.activeElement).toBe(input);
    await userEvent.keyboard("{Tab}"); // Starts a fresh lookup on "Polly", which uniquely matches itself.
    expect(input.value).toBe("get Polly");

    await userEvent.clear(input);
    await userEvent.type(input, "give p");
    await userEvent.keyboard("{Tab}{Tab}{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "give Polly" });
    expect(input.value).toBe("");
    expect(popup()).toBeNull();
  });

  it("completes the thing after Tab completed an @ command, in place of its slot", async () => {
    const { input } = await connectedConsole();
    await userEvent.type(input, "@exa");
    await waitFor(() => expect(screen.queryByRole("listbox", { name: "Commands" })).not.toBeNull());
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("@examine "); // Pattern stays in the inline hint, not the input.
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("@examine potted plant"); // First in-reach target (current player sorted last).
    await userEvent.clear(input);
    await userEvent.type(input, "@examine pol");
    expect(screen.queryByRole("listbox", { name: "Commands" })).not.toBeNull();
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("@examine Polly");
    expect(screen.queryByRole("listbox", { name: "Commands" })).toBeNull();
  });

  it("asks for the things again as the room changes, and completes those of the room the player is in", async () => {
    const { server, input } = await connectedConsole();
    const asked = sent(server, "GET", "/api/commands").length;
    await userEvent.type(input, "north{Enter}");
    await waitFor(() => expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(asked));
    await waitFor(async () => {
      await userEvent.clear(input);
      await userEvent.type(input, "look at g");
      await userEvent.keyboard("{Tab}");
      expect(input.value).toBe("look at Garden"); // Leading article stripped.
    });
  });

  it("asks for the things again after a line is sent, so that one made since is there to complete", async () => {
    const { server, input } = await connectedConsole();
    make(server, { parent: PET, name: "Quill", where: "here" }); // Created out-of-band without a room event.
    await userEvent.type(input, "get qu");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("get qu"); // Not yet in the cached list.
    await userEvent.clear(input);
    const asked = sent(server, "GET", "/api/commands").length;
    await userEvent.type(input, "wave{Enter}");
    await waitFor(() => expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(asked));
    await waitFor(async () => {
      await userEvent.clear(input);
      await userEvent.type(input, "get qu");
      await userEvent.keyboard("{Tab}");
      expect(input.value).toBe("get Quill");
    });
  });

  it("completes the command word as before, where the server lists no things", async () => {
    const { server, input } = await connectedConsole((s) => {
      const handle = s.handle.bind(s);
      vi.spyOn(s, "handle").mockImplementation((method, url, body) => {
        const [status, reply] = handle(method, url, body);
        if (url.pathname !== "/api/commands") return [status, reply];
        const { things: _things, ...older } = reply as Record<string, unknown>;
        return [status, older];
      });
    });
    expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(0);
    await userEvent.type(input, "get po");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("get po");
    expect(popup()).toBeNull();
    await userEvent.clear(input);
    await userEvent.type(input, "wa");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("wave");
  });
});
