// Tests location-driven state: the exits chip bar above the command line, deterministic exit ordering,
// live room-card tracking, presence dot updates, and the Layout menu toggle for the exits bar.

import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { LAYOUT_KEY } from "../../layout";
import { EXITS_HINT } from "../workspace/LayoutMenu";
import { ALICE, FIRST_ROOM, MERLIN } from "../../mock/server";
import { aboveCommandLine, mockServer, startIn } from "../../test/helpers";

/** Render the app as Alice and wait for the initial `look` room card. */
async function inTheRoom() {
  startIn("play");
  const server = mockServer({ loggedIn: "alice", roomEvents: true });
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "look{Enter}");
  await within(log).findByRole("region", { name: "The First Room" });
  return { server, log };
}

const row = () => screen.queryByRole("navigation", { name: "Exits" });
const directions = () => Array.from(row()?.querySelectorAll("button") ?? []).map((b) => b.textContent);
/** Return `[aria-label, data-live]` pairs for room cards in the transcript. */
const live = (log: HTMLElement) =>
  within(log)
    .queryAllByRole("region")
    .filter((r) => r.dataset.live !== undefined)
    .map((r) => [r.getAttribute("aria-label"), r.dataset.live]);

/** Build a server `location` event. */
function location(id: number | null, name: string, exits: object[] = [], players: object[] = []) {
  return { type: "location", id, name, exits, players };
}

describe("Console, where the player is", () => {
  it("shows the room's ways out above the command line, and a click goes through one", async () => {
    const { server, log } = await inTheRoom();
    expect(directions()).toEqual(["north"]); // From the initial location event on connect.
    // Exits appear only in the dock bar above the command form, not inside the transcript or room card.
    const input = screen.getByRole("textbox", { name: "Command" });
    expect(aboveCommandLine(input.closest("form")!)).toBe(row());
    expect(log.contains(row())).toBe(false);
    // All buttons inside the room card are interactive object names, not exits.
    const card = within(log).getByRole("region", { name: "The First Room" });
    expect(within(card).getAllByRole("button").every((b) => b.dataset.part !== undefined)).toBe(true);
    expect(within(card).queryByRole("button", { name: "north" })).toBeNull();

    const focus = vi.spyOn(input, "focus");
    await userEvent.click(within(row()!).getByRole("button", { name: "north" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "north" });
    await within(log).findByText("› north");
    await within(log).findByRole("region", { name: "The Garden" });
    await waitFor(() => expect(directions()).toEqual(["south"]));
    expect(live(log)).toEqual([
      ["The First Room", "false"],
      ["The Garden", "true"],
    ]);
    expect(document.activeElement).toBe(input);
    expect(focus.mock.calls).toEqual([[{ preventScroll: true }]]); // Scroll-free focus on the fixed command bar.
  });

  it("takes the row from the location event alone, never from a room card", async () => {
    const { server, log } = await inTheRoom();
    // Exits on a legacy `room` card do not override the `location` event.
    server.socket.emit({
      type: "room",
      id: FIRST_ROOM,
      name: "The First Room",
      description: "",
      exits: [{ direction: "down", id: 70 }],
      contents: [],
      players: [],
    });
    await waitFor(() => expect(within(log).getAllByRole("region", { name: "The First Room" })).toHaveLength(2));
    expect(directions()).toEqual(["north"]);
    // `location` events update the exits bar directly, hiding it when empty or nowhere.
    server.socket.emit(location(FIRST_ROOM, "The First Room", [{ direction: "out", id: 51 }, { direction: "up", id: 52 }]));
    await waitFor(() => expect(directions()).toEqual(["up", "out"])); // Canonical order places "up" before "out".
    server.socket.emit(location(FIRST_ROOM, "The First Room"));
    await waitFor(() => expect(row()).toBeNull());
    // Nowhere (`id: null`): hide exits and clear live state on all cards.
    server.socket.emit(location(null, ""));
    await waitFor(() => expect(live(log).every(([, on]) => on === "false")).toBe(true));
    expect(row()).toBeNull();
  });

  // Rooms whose custom `look_self` emits plain text still update the exits bar and live-card tracking via `location`.
  it("follows where the player is through a room whose look sends no card", async () => {
    const { server, log } = await inTheRoom();
    expect(live(log)).toEqual([["The First Room", "true"]]);
    // Enter a room that only emits plain text.
    server.socket.emit(location(60, "The Cellar", [{ direction: "up", id: 61 }]));
    server.socket.emit({ type: "text", text: "The Cellar\nIt is too dark to see.", run: 9 });
    await within(log).findByText(/It is too dark to see\./);
    await waitFor(() => expect(directions()).toEqual(["up"]));
    expect(live(log)).toEqual([["The First Room", "false"]]); // Previous room card is no longer live.
    // Returning to The First Room does not reactivate an older card shown before leaving.
    server.socket.emit(location(FIRST_ROOM, "The First Room", [{ direction: "north", id: 12 }]));
    await waitFor(() => expect(directions()).toEqual(["north"]));
    expect(live(log)).toEqual([["The First Room", "false"]]);
    // A fresh `look` creates a new live card.
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "look{Enter}");
    await waitFor(() =>
      expect(live(log)).toEqual([
        ["The First Room", "false"],
        ["The First Room", "true"],
      ]),
    );
  });

  // Looking at a remote room renders a non-live card without changing the current room's exits bar.
  it("shows a room elsewhere as a card that is not the player's, and leaves the row as it was", async () => {
    const { server, log } = await inTheRoom();
    const garden = server.exits.get(FIRST_ROOM)![0].to!;
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), `look #${garden}{Enter}`);
    const card = await within(log).findByRole("region", { name: "The Garden" });
    expect(within(card).getByText("Roses, and a bench in the sun.")).toBeDefined();
    expect(card.dataset.live).toBe("false");
    expect(live(log)).toEqual([
      ["The First Room", "true"],
      ["The Garden", "false"],
    ]);
    expect(directions()).toEqual(["north"]);
  });

  it("shows a way someone else dug from the room at once, from the location event, with no HTTP read", async () => {
    const { server } = await inTheRoom();
    const before = server.log.length;
    expect(server.digBy(MERLIN, FIRST_ROOM, "east to The Shed")).toMatch(/^You dig east to The Shed/);
    await waitFor(() => expect(directions()).toEqual(["north", "east"]));
    expect(server.log.slice(before).filter((r) => r.includes("/props/exits") || r.startsWith("GET /api/objects/")))
      .toEqual([]);
    await userEvent.click(within(row()!).getByRole("button", { name: "east" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "east" });
  });

  it("shows the way the player dug, with no look", async () => {
    const { log } = await inTheRoom();
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "@dig west to The Shed{Enter}");
    await within(log).findByText(/^You dig west to The Shed/);
    await waitFor(() => expect(directions()).toEqual(["north", "west"]));
  });

  // Virtual exits returned as direction strings by `get_display_exits` render as clickable chips too.
  it("shows ways out that are no exits as chips that run their direction", async () => {
    const { server } = await inTheRoom();
    server.ways.set(FIRST_ROOM, ["left", "right"]);
    server.exitsChanged(FIRST_ROOM); // Simulates a maze verb calling `tell_exits`.
    await waitFor(() => expect(directions()).toEqual(["north", "left", "right"]));
    await userEvent.click(within(row()!).getByRole("button", { name: "left" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "left" });
  });

  it("gives the card of the room the player is in the dots it says, and the location's that come after", async () => {
    const { server, log } = await inTheRoom();
    const card = within(log).getByRole("region", { name: "The First Room" });
    const dot = () => card.querySelector("[data-status]")?.getAttribute("data-status");
    expect(dot()).toBe("offline"); // Initial status from `look`.
    server.socket.emit(location(FIRST_ROOM, "The First Room", [], [{ id: MERLIN, name: "Merlin", status: "away" }]));
    await waitFor(() => expect(dot()).toBe("away"));
    // Non-live cards for other rooms preserve the status from their own `look`.
    const far = { id: 99, name: "The Far Room", kind: "room" } as const;
    const merlin = { id: MERLIN, name: "Merlin", kind: "player", status: "online" } as const;
    const text = "The Far Room\nMerlin is here.";
    server.socket.emit({ type: "text", kind: "room", run: 70, text, parts: [far, "\n", merlin, " is here."] });
    const elsewhere = await within(log).findByRole("region", { name: "The Far Room" });
    const named = within(elsewhere).getByRole("button", { name: "Merlin" });
    expect(named.querySelector("[data-status]")?.getAttribute("data-status")).toBe("online");
    expect(dot()).toBe("away");
  });

  it("gives a room event's card, from a world at core 25, its own dots, and the live one the location's", async () => {
    startIn("play");
    const server = mockServer({ loggedIn: "alice", roomEvents: true, core25: true });
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(`Connected as Alice (#${ALICE}).`);
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "look{Enter}");
    const card = await within(log).findByRole("region", { name: "The First Room" });
    const dot = () => within(card).getByRole("img").dataset.status;
    expect(dot()).toBe("offline");
    server.socket.emit(location(FIRST_ROOM, "The First Room", [], [{ id: MERLIN, name: "Merlin", status: "away" }]));
    await waitFor(() => expect(dot()).toBe("away"));
    // Non-live legacy cards preserve their own snapshot status.
    server.socket.emit({
      type: "room",
      id: 99,
      name: "The Far Room",
      description: "",
      exits: [],
      contents: [],
      players: [{ id: MERLIN, name: "Merlin", status: "online" }],
    });
    const far = await within(log).findByRole("region", { name: "The Far Room" });
    expect(within(far).getByRole("img").dataset.status).toBe("online");
  });

  // Exits are sorted canonically so rotating maze rooms cannot shift button positions between moves.
  it("keeps its ways in one order across moves, however the room orders them: directions first, then by name", async () => {
    const { server } = await inTheRoom();
    const way = (direction: string) => ({ direction, id: null });
    const stacks = (...passages: string[]) =>
      location(39, "The Stacks", [{ direction: "up", id: 41 }, ...passages.map(way)]);
    server.socket.emit(stacks("left", "right", "down"));
    await waitFor(() => expect(directions()).toEqual(["up", "down", "left", "right"]));
    const before = row()!.querySelectorAll("button")[2];
    expect(before.textContent).toBe("left");
    // Even when the server permutes exit order after each move, button order stays fixed.
    await userEvent.click(within(row()!).getByRole("button", { name: "left" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "left" });
    server.socket.emit(stacks("right", "down", "left"));
    await waitFor(() => expect(directions()).toEqual(["up", "down", "left", "right"]));
    server.socket.emit(stacks("down", "left", "right"));
    await waitFor(() => expect(directions()).toEqual(["up", "down", "left", "right"]));
    expect(row()!.querySelectorAll("button")[2].textContent).toBe("left");
    // Compass directions (including abbreviations), up/down, in/out, then alphabetical names.
    server.socket.emit(location(42, "The Archive", [way("onward"), way("Out"), way("n"), way("a dusty stair"), way("se")]));
    await waitFor(() => expect(directions()).toEqual(["n", "se", "Out", "a dusty stair", "onward"]));
    server.socket.emit(stacks("left", "down", "right"));
    await waitFor(() => expect(directions()).toEqual(["up", "down", "left", "right"]));
  });

  it("is hidden by a switch in the Layout menu, which the browser remembers", async () => {
    await inTheRoom();
    await userEvent.click(screen.getByRole("button", { name: "Layout" }));
    const menu = screen.getByRole("group", { name: "Layout" });
    const toggle = within(menu).getByRole("switch", { name: "Exits above the command line" }) as HTMLInputElement;
    expect(toggle.checked).toBe(true);
    // Toggle description tells users that `@exits` lists exits when the bar is hidden.
    expect(within(menu).getByRole("switch", { description: EXITS_HINT })).toBe(toggle);
    expect(EXITS_HINT).toMatch(/@exits lists them/);
    await userEvent.click(toggle);
    expect(row()).toBeNull();
    expect(JSON.parse(localStorage.getItem(LAYOUT_KEY)!).exits).toBe(false);

    // Preference persists across reloads and can be re-enabled from Build view.
    cleanup();
    await inTheRoom();
    expect(row()).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    await userEvent.click(screen.getByRole("button", { name: "Layout" }));
    const building = screen.getByRole("group", { name: "Layout" });
    await userEvent.click(within(building).getByRole("switch", { name: "Exits above the command line" }));
    await waitFor(() => expect(directions()).toEqual(["north"]));
    expect(JSON.parse(localStorage.getItem(LAYOUT_KEY)!).exits).toBe(true);
  });
});
