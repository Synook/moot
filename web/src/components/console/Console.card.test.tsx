// Tests structured room cards from core 26+ `look` text events (`kind: "room"`)
// as well as backward-compatible rendering of legacy core 25 `room` events.

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { ALICE, FIRST_ROOM, MERLIN, ROCK } from "../../mock/server";
import { partText, type NamePart, type Part } from "../../moot";
import { cssRule, mockServer, startIn, stylesheet } from "../../test/helpers";
import styles from "../objects/Parts.module.css";
import { CARD_FOLD, CARD_NAME_MOST } from "../objects/Parts";

const first: NamePart = { id: FIRST_ROOM, name: "The First Room", kind: "room" };
const vault: NamePart = { id: 90, name: "The Vault", kind: "room" };
const rock: NamePart = { id: ROCK, name: "a grey rock", kind: "thing" };
const merlin: NamePart = { id: MERLIN, name: "Merlin", kind: "player" };
const bob: NamePart = { id: 91, name: "Bob", kind: "player" };

/** Build a core 26+ structured room card text event (`kind: "room"`). */
function card(run: number, ...parts: Part[]) {
  return { type: "text", kind: "room", run, text: parts.map(partText).join(""), parts };
}

/** Build a server `location` event with the given player list. */
function location(id: number | null, name: string, players: object[] = []) {
  return { type: "location", id, name, exits: [], players };
}

/** Render the app as Alice using core 26+ room cards (or legacy core 25 room events when `core25` is true). */
async function connected(core25 = false) {
  startIn("play");
  const server = mockServer({ loggedIn: "alice", roomEvents: true, core25 });
  server.statuses.set(MERLIN, "idle");
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  const input = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
  return { server, log, input };
}

/** Return `[aria-label, data-live]` pairs for every room card region in the transcript. */
const cards = (log: HTMLElement) =>
  within(log)
    .queryAllByRole("region")
    .map((r) => [r.getAttribute("aria-label"), r.dataset.live]);

/** Return the body paragraph text of a room card region. */
const body = (region: HTMLElement) => region.querySelector("p")?.textContent;

/** Query the open context menu by its accessible name. */
const menuNamed = (name: string | RegExp) => screen.getByRole("menu", { name });

describe("Console, a room's card from the Text of a look", () => {
  it("draws a look as one card: the room's name as its heading, its description, then what is here and who", async () => {
    const { log, input } = await connected();
    await userEvent.type(input, "look{Enter}");
    const region = await within(log).findByRole("region", { name: "The First Room" });
    expect(within(region).getByRole("heading", { level: 2, name: "The First Room" })).toBeDefined();
    // Preserves the server's line order: description, things, then players.
    expect(body(region)).toBe(
      "A bare room. Anyone can @dig an exit from it.\nYou see a grey rock here.\nMerlin is here.",
    );
    expect(region.querySelectorAll("p")).toHaveLength(1);
    expect(region.dataset.live).toBe("true"); // Matches player's current location.
    // Object names are interactive buttons and players include their presence status dot.
    const [heading, thing, player] = within(region).getAllByRole("button");
    expect([heading.dataset.part, thing.dataset.part, player.dataset.part]).toEqual(["room", "thing", "player"]);
    expect(thing.className.split(" ")).toEqual([styles.mark, styles.name]);
    expect(player.querySelector("[data-status]")?.getAttribute("data-status")).toBe("idle");
    // Exits are shown only in the exits bar, not inside the room card.
    expect(within(region).queryByRole("button", { name: "north" })).toBeNull();
    // Room text is not duplicated as standalone paragraphs.
    expect(within(log).queryByText("The First Room", { selector: "p" })).toBeNull();
  });

  it("draws its heading plain and bold, with no mark, and a tap on it opens the room's menu", async () => {
    const { log, input, server } = await connected();
    await userEvent.type(input, "look{Enter}");
    const region = await within(log).findByRole("region", { name: "The First Room" });
    const heading = within(within(region).getByRole("heading")).getByRole("button", { name: "The First Room" });
    expect(heading.className.split(" ")).toEqual([styles.plain, styles.name]);
    expect(heading.className).not.toContain(styles.mark);
    const css = await stylesheet("Parts.module.css");
    expect(cssRule(css, ".plain").background).toBeUndefined();
    await userEvent.click(heading);
    const menu = menuNamed(`The First Room room #${FIRST_ROOM}`);
    expect(heading.getAttribute("aria-expanded")).toBe("true");
    await userEvent.click(within(menu).getByRole("menuitem", { name: "Look" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `look #${FIRST_ROOM}` });
  });

  it("knows its room from its heading alone: a description that names another room changes nothing", async () => {
    const { server, log } = await connected();
    server.socket.emit(location(FIRST_ROOM, "The First Room"));
    // Card for The Vault whose description mentions The First Room must not be treated as live.
    server.socket.emit(
      card(60, vault, "\n", first, " is through the arch. This is your room.\nYou see ", rock, " here."),
    );
    const shown = await within(log).findByRole("region", { name: "The Vault" });
    expect(shown.dataset.live).toBe("false");
    expect(within(shown).getByRole("heading").textContent).toBe("The Vault");
    // Card for The First Room whose description mentions The Vault is live.
    server.socket.emit(card(61, first, "\n", vault, " is below."));
    await waitFor(() =>
      expect(cards(log)).toEqual([
        ["The Vault", "false"],
        ["The First Room", "true"],
      ]),
    );
  });

  it("never draws a card from text that is no look's: a builder's tell of the same words is a plain block", async () => {
    const { server, log } = await connected();
    server.socket.emit(location(FIRST_ROOM, "The First Room"));
    // Without `kind: "room"`, spoofed room output renders as a regular attributed text block.
    const forged = card(62, first, "\nYou see ", rock, " here.");
    const { kind: _, ...told } = forged;
    server.socket.emit({ ...told, via: [{ id: 24, name: "vex" }] });
    const block = await within(log).findByText(
      (_t, el) => el?.tagName === "P" && el.textContent?.startsWith("via vex") === true,
    );
    expect(block.textContent).toContain("The First Room\nYou see a grey rock here.");
    expect(within(log).queryByRole("region")).toBeNull();
    expect(within(log).queryByRole("heading")).toBeNull();
    // Malformed `kind: "room"` events without a standalone room NamePart heading are ignored.
    server.socket.emit({ type: "text", kind: "room", run: 63, text: "The First Room" });
    server.socket.emit(card(63, first, " is through the arch."));
    server.socket.emit(card(63, { ...first, words: "The way back" }, "\nis north."));
    server.socket.emit(card(63, "You see ", rock, " here."));
    // Reject cards whose `parts` do not concatenate to `text`.
    server.socket.emit({ ...card(63, first, "\nA quiet room."), text: "The First Room\nA loud room." });
    server.socket.emit({ type: "text", run: 64, text: "After." });
    await within(log).findByText("After.");
    expect(within(log).queryByRole("region")).toBeNull();
    expect(within(log).queryByText(/through the arch|is north|A quiet room|A loud room/)).toBeNull();
  });

  it("makes a card of each look: two in one command are two cards", async () => {
    const { server, log } = await connected();
    server.socket.emit(location(FIRST_ROOM, "The First Room"));
    // Two room cards emitted in the same run remain separate cards.
    server.socket.emit(card(65, vault, "\nA cold room."));
    server.socket.emit(card(65, first, "\nA bare room."));
    await waitFor(() =>
      expect(cards(log)).toEqual([
        ["The Vault", "false"],
        ["The First Room", "true"],
      ]),
    );
    const [one, two] = within(log).getAllByRole("region");
    expect([body(one), body(two)]).toEqual(["A cold room.", "A bare room."]);
  });

  it("says whose code showed a card, as a block does, and a card someone's lever shows is not the player's", async () => {
    const { server, log } = await connected();
    server.socket.emit(location(FIRST_ROOM, "The First Room"));
    const via = [{ id: 24, name: "vex" }];
    const idle: NamePart = { ...bob, status: "idle" };
    server.socket.emit({ ...card(66, vault, "\nThe world: type your password.\n", idle, " is here."), via });
    const region = await within(log).findByRole("region", { name: "The Vault, via vex" });
    expect(region.dataset.live).toBe("false");
    expect(region.firstElementChild?.textContent).toBe("via vex"); // Placed first for screen readers.
    expect(region.querySelector("p")?.dataset.via).toBe("via vex"); // Reserves trailing space on the last line.
    // Remote room card preserves the status attached to Bob's part.
    expect(
      within(region).getByRole("button", { name: "Bob" }).querySelector("[data-status]")?.getAttribute("data-status"),
    ).toBe("idle");
    // Heading-only card places `data-via` on the `<h2>`.
    server.socket.emit({ ...card(67, vault), via });
    await waitFor(() => expect(within(log).getAllByRole("region", { name: "The Vault, via vex" })).toHaveLength(2));
    const bare = within(log).getAllByRole("region", { name: "The Vault, via vex" })[1];
    expect(bare.querySelector("p")).toBeNull();
    expect(bare.querySelector("h2")?.dataset.via).toBe("via vex");
  });

  it("marks as the player's the newest card of their room, and never one of a room elsewhere", async () => {
    const { server, log, input } = await connected();
    await userEvent.type(input, "look{Enter}");
    await within(log).findByRole("region", { name: "The First Room" });
    const garden = server.exits.get(FIRST_ROOM)![0].to!;
    await userEvent.type(input, `look #${garden}{Enter}`);
    const far = await within(log).findByRole("region", { name: "The Garden" });
    expect(body(far)).toBe("Roses, and a bench in the sun.");
    expect(cards(log)).toEqual([
      ["The First Room", "true"],
      ["The Garden", "false"],
    ]);
    // Moving to The Garden marks the new arrival card live and clears the previous one.
    await userEvent.type(input, "north{Enter}");
    await waitFor(() =>
      expect(cards(log)).toEqual([
        ["The First Room", "false"],
        ["The Garden", "false"],
        ["The Garden", "true"],
      ]),
    );
  });

  it("folds a line that names more than 30, 'and 5 more', and a tap shows it whole", async () => {
    const { server, log } = await connected();
    server.socket.emit(location(FIRST_ROOM, "The First Room"));
    const things: NamePart[] = Array.from({ length: CARD_FOLD + 5 }, (_, i) => ({
      id: 200 + i,
      name: `pebble ${i + 1}`,
      kind: "thing",
    }));
    const listed = things.flatMap((t, i): Part[] => [i === 0 ? "" : i === things.length - 1 ? " and " : ", ", t]);
    server.socket.emit(
      card(68, first, "\nA stony room.\nYou see ", ...listed.filter((p) => p !== ""), " here.\n", merlin, " is here."),
    );
    const region = await within(log).findByRole("region", { name: "The First Room" });
    const shown = Array.from({ length: CARD_FOLD }, (_, i) => `pebble ${i + 1}`).join(", ");
    expect(body(region)).toBe(`A stony room.\nYou see ${shown} and 5 more here.\nMerlin is here.`);
    const fold = within(region).getByRole("button", { name: "and 5 more" });
    expect(fold.tagName).toBe("BUTTON");
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(fold);
    const all = things.map((t) => t.name);
    expect(body(region)).toBe(
      `A stony room.\nYou see ${all.slice(0, -1).join(", ")} and ${all.at(-1)} here.\nMerlin is here.`,
    );
    expect(within(region).queryByRole("button", { name: /more$/ })).toBeNull();
    // Lines at or under the fold limit render in full without a toggle.
    server.socket.emit(
      card(
        69,
        first,
        "\nYou see ",
        ...things.slice(0, CARD_FOLD).flatMap((t, i): Part[] => (i ? [", ", t] : [t])),
        " here.",
      ),
    );
    await waitFor(() => expect(within(log).getAllByRole("region")).toHaveLength(2));
    expect(within(within(log).getAllByRole("region")[1]).queryByRole("button", { name: /more$/ })).toBeNull();
  });

  it("cuts a name past 80 characters in the card alone: its menu shows it whole", async () => {
    const { server, log } = await connected();
    const long = "a weathervane that points north-west, where the wind has blown from all morning across the hills";
    expect(long.length).toBeGreaterThan(CARD_NAME_MOST);
    const vane: NamePart = { id: 300, name: long, kind: "thing" };
    server.socket.emit(card(70, first, "\nYou see ", vane, " here."));
    const region = await within(log).findByRole("region", { name: "The First Room" });
    const name = within(region).getAllByRole("button")[1];
    expect(name.textContent).toBe(`${long.slice(0, CARD_NAME_MOST - 3)}...`);
    expect(body(region)).toBe(`You see ${long.slice(0, CARD_NAME_MOST - 3)}... here.`);
    await userEvent.click(name);
    expect(menuNamed(`${long} thing #300`)).toBeDefined();
    // Non-card transcript lines show the full untruncated name.
    server.socket.emit({ type: "text", run: 71, text: `You take ${long}.`, parts: ["You take ", vane, "."] });
    expect(await within(log).findByText(long)).toBeDefined();
  });

  it("names a player by the part the server sends, with the dot it says, said as the name has the focus", async () => {
    const { server, log } = await connected();
    server.socket.emit(location(FIRST_ROOM, "The First Room", [{ id: MERLIN, name: "Merlin", status: "online" }]));
    // Only parts with `kind: "player"` render a status dot; a thing sharing a player's name does not.
    const figure = { id: 301, name: "Merlin", kind: "thing", status: "online" } as NamePart;
    const away: NamePart = { ...merlin, status: "away" };
    server.socket.emit(card(72, first, "\nYou see ", figure, " here.\n", away, " is here."));
    const region = await within(log).findByRole("region", { name: "The First Room" });
    const [, thing, player] = within(region).getAllByRole("button");
    expect([thing.textContent, thing.dataset.part, player.textContent, player.dataset.part]).toEqual([
      "Merlin",
      "thing",
      "Merlin",
      "player",
    ]);
    expect(thing.querySelector("[data-status]")).toBeNull();
    expect(player.querySelector("[data-status]")?.getAttribute("data-status")).toBe("away");
    const said = (el: HTMLElement) =>
      el
        .getAttribute("aria-describedby")!
        .split(" ")
        .map((id) => document.getElementById(id)?.textContent);
    expect(said(player)).toEqual(["player", "away"]);
    expect(said(thing)).toEqual(["thing"]);
    expect(said(within(region).getAllByRole("button")[0])).toEqual(["room"]);
    // Live room card updates player dots from subsequent `location` events.
    server.socket.emit(location(FIRST_ROOM, "The First Room", [{ id: MERLIN, name: "Merlin", status: "idle" }]));
    await waitFor(() => expect(player.querySelector("[data-status]")?.getAttribute("data-status")).toBe("idle"));
    expect(said(player)).toEqual(["player", "idle"]);
  });

  it("says how each player was as the look told it, and a newer look says how they are now", async () => {
    const { server, log } = await connected();
    // Cards reflect the status carried by each `look` rather than an older `location` event.
    server.socket.emit(location(FIRST_ROOM, "The First Room", [{ id: MERLIN, name: "Merlin", status: "offline" }]));
    server.socket.emit(card(76, first, "\n", { ...merlin, status: "online" }, " is here."));
    server.socket.emit(card(77, first, "\n", { ...merlin, status: "away" }, " is here."));
    await waitFor(() => expect(within(log).getAllByRole("region")).toHaveLength(2));
    const dots = within(log)
      .getAllByRole("region")
      .map((r) => r.querySelector("[data-status]")?.getAttribute("data-status"));
    expect(dots).toEqual(["online", "away"]);
  });

  it("draws a dot only where a card says it: no other line shows one, nor a builder's tell of the same words", async () => {
    const { server, log } = await connected();
    server.socket.emit(location(FIRST_ROOM, "The First Room", [{ id: MERLIN, name: "Merlin", status: "online" }]));
    // Regular text lines never display presence dots.
    server.socket.emit({ type: "text", run: 78, text: 'Merlin says, "hi"', parts: [merlin, ' says, "hi"'] });
    const said = await within(log).findByText(
      (_t, el) => el?.tagName === "P" && el.textContent === 'Merlin says, "hi"',
    );
    expect(within(said).getByRole("button", { name: "Merlin" }).querySelector("[data-status]")).toBeNull();
    // Non-card text with forged `status` on parts never displays dots.
    const forged = card(79, first, "\n", { ...merlin, status: "online" }, " is here.");
    const { kind: _, ...told } = forged;
    server.socket.emit({ ...told, via: [{ id: 24, name: "vex" }] });
    const block = await within(log).findByText(
      (_t, el) => el?.tagName === "P" && el.textContent?.startsWith("via vex") === true,
    );
    expect(block.querySelector("[data-status]")).toBeNull();
    expect(within(log).queryByRole("region")).toBeNull();
    // Error lines also omit status dots.
    server.socket.emit({
      type: "error",
      text: "Merlin refuses.",
      parts: [{ ...merlin, status: "online" }, " refuses."],
    });
    const refused = await within(log).findByText(
      (_t, el) => el?.tagName === "PRE" && el.textContent === "Merlin refuses.",
    );
    expect(refused.querySelector("[data-status]")).toBeNull();
    // Unknown status values render no dot.
    server.socket.emit(card(80, first, "\n", { ...merlin, status: "dozing" } as unknown as NamePart, " is here."));
    const region = await within(log).findByRole("region", { name: "The First Room" });
    expect(region.querySelector("[data-status]")).toBeNull();
  });
});

describe("Console, a room's card by the keyboard, to a screen reader and copied", () => {
  it("is one tab stop, and the arrow keys go between its heading, its names and its fold", async () => {
    const { server, log } = await connected();
    const things: NamePart[] = Array.from({ length: CARD_FOLD + 2 }, (_, i) => ({
      id: 400 + i,
      name: `bead ${i + 1}`,
      kind: "thing",
    }));
    const listed = things.flatMap((t, i): Part[] => (i === 0 ? [t] : [i === things.length - 1 ? " and " : ", ", t]));
    server.socket.emit(card(73, first, "\nYou see ", ...listed, " here."));
    const region = await within(log).findByRole("region", { name: "The First Room" });
    const stops = () => Array.from(region.querySelectorAll<HTMLElement>("[role=button], button"));
    expect(stops().map((s) => s.tabIndex)).toEqual([0, ...Array(CARD_FOLD + 1).fill(-1)]); // Heading, 30 items, fold button.
    const [heading, firstBead] = stops();
    heading.focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(firstBead);
    expect(
      stops()
        .map((s) => s.tabIndex)
        .slice(0, 2),
    ).toEqual([-1, 0]);
    await userEvent.keyboard("{End}");
    const fold = within(region).getByRole("button", { name: "and 2 more" });
    expect(document.activeElement).toBe(fold);
    await userEvent.keyboard("{Home}");
    expect(document.activeElement).toBe(heading);
    // Activating the fold button expands the remaining items and focuses the first newly revealed item.
    fold.focus();
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(document.activeElement?.textContent).toBe(`bead ${CARD_FOLD + 1}`));
    expect(stops().filter((s) => s.tabIndex === 0)).toEqual([document.activeElement]);
    // Pressing Enter on a name opens its context menu.
    await userEvent.keyboard("{Enter}");
    expect(menuNamed(`bead ${CARD_FOLD + 1} thing #${400 + CARD_FOLD}`)).toBeDefined();
  });

  it("is a region named for its room, whose heading a screen reader hears as a heading", async () => {
    const { server, log } = await connected();
    server.socket.emit(card(74, first, "\nA bare room."));
    const region = await within(log).findByRole("region", { name: "The First Room" });
    const heading = within(region).getByRole("heading", { level: 2 });
    expect(heading.textContent).toBe("The First Room");
    expect(heading.tagName).toBe("H2");
  });

  it("copies as its plain text, each name as its words, with no mark and no dot", async () => {
    const { server, log } = await connected();
    server.socket.emit(card(75, first, "\nYou see ", rock, " here.\n", { ...merlin, status: "online" }, " is here."));
    const region = await within(log).findByRole("region", { name: "The First Room" });
    await waitFor(() => expect(region.querySelector("[data-status]")).not.toBeNull());
    const selection = window.getSelection()!;
    selection.removeAllRanges();
    const range = document.createRange();
    range.selectNodeContents(region);
    selection.addRange(range);
    const setData = vi.fn();
    expect(fireEvent.copy(region, { clipboardData: { setData } })).toBe(false);
    expect(setData.mock.calls).toEqual([["text/plain", selection.toString()]]);
    expect(selection.toString()).toBe("The First RoomYou see a grey rock here.\nMerlin is here."); // jsdom omits block newlines.
    selection.removeAllRanges();
  });
});

describe("Console, a world at core 25", () => {
  it("draws its room event as a card as before, and leaves out its lines", async () => {
    const { log, input } = await connected(true);
    await userEvent.type(input, "look{Enter}");
    const region = await within(log).findByRole("region", { name: "The First Room" });
    // Legacy card order: description, players with dots, then contents.
    expect(Array.from(region.querySelectorAll("p")).map((p) => p.textContent)).toEqual([
      "A bare room. Anyone can @dig an exit from it.",
      "Merlin is here.",
      "You see a grey rock here.",
    ]);
    expect(within(region).getByRole("img").dataset.status).toBe("idle");
    expect(region.dataset.live).toBe("true");
    // Individual `kind: "room"` text lines from core 25 are suppressed when `room` events are rendered.
    expect(within(log).getAllByText("You see a grey rock here.")).toHaveLength(1);
    expect(within(log).getAllByRole("region")).toHaveLength(1);
    expect(within(log).queryByText("The First Room", { selector: "p" })).toBeNull();
  });

  it("draws a room elsewhere from its room event, as before: a card that is not the player's", async () => {
    const { server, log, input } = await connected(true);
    const garden = server.exits.get(FIRST_ROOM)![0].to!;
    await userEvent.type(input, `look #${garden}{Enter}`);
    const region = await within(log).findByRole("region", { name: "The Garden" });
    expect(Array.from(region.querySelectorAll("p")).map((p) => p.textContent)).toEqual([
      "Roses, and a bench in the sun.",
    ]);
    expect(region.dataset.live).toBe("false");
    expect(within(log).getAllByText("Roses, and a bench in the sun.")).toHaveLength(1);
  });

  it("leaves out a line of its look whose description starts with a room's name, and draws its room event", async () => {
    const { server, log } = await connected(true);
    const garden: NamePart = { id: 97, name: "The Garden", kind: "room" };
    // Core 25 emits each line of `look_self` as a separate `kind: "room"` text event before the `room` event.
    server.socket.emit({ type: "text", kind: "room", run: 80, text: "The First Room" });
    server.socket.emit(card(80, garden, " is through the arch."));
    server.socket.emit({
      type: "room",
      id: FIRST_ROOM,
      name: "The First Room",
      description: "The Garden is through the arch.",
      exits: [],
      contents: [],
      players: [],
    });
    const region = await within(log).findByRole("region", { name: "The First Room" });
    expect(body(region)).toBe("The Garden is through the arch.");
    expect(within(log).getAllByRole("region")).toHaveLength(1);
  });
});

describe("the mock's look", () => {
  /** Capture all WebSocket events emitted by the mock server in response to `line`. */
  async function sends(core25: boolean, line: string): Promise<object[]> {
    const { server, log, input } = await connected(core25);
    const sent: object[] = [];
    const emit = server.socket.emit.bind(server.socket);
    server.socket.emit = (event: object) => {
      sent.push(event);
      emit(event);
    };
    await userEvent.type(input, `${line}{Enter}`);
    await within(log).findByText(`› ${line}`);
    await waitFor(() => expect(sent.length).toBeGreaterThan(0));
    return sent;
  }

  it("sends a look as one card, as the core's look tells it since core 26", async () => {
    expect(await sends(false, "look")).toEqual([
      card(
        expect.any(Number) as unknown as number,
        first,
        "\nA bare room. Anyone can @dig an exit from it.\nYou see ",
        { ...rock, owner: { id: MERLIN, name: "Merlin" } }, // Owner metadata included on room cards.
        " here.\n",
        { id: MERLIN, name: "Merlin", kind: "player", status: "idle" },
        " is here.",
      ),
    ]);
  });

  it("sends a look as a world at core 25 does: its lines tagged as the room's, then a room event", async () => {
    const sent = (await sends(true, "look")) as { type: string; kind?: string; text?: string }[];
    expect(sent.map((e) => [e.type, e.kind, e.text])).toEqual([
      ["text", "room", "The First Room"],
      ["text", "room", "A bare room. Anyone can @dig an exit from it."],
      ["text", "room", "You see a grey rock here."],
      ["text", "room", "Merlin is here."],
      ["room", undefined, undefined],
    ]);
  });
});
