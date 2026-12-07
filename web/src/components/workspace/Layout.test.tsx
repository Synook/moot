import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import {
  DEFAULT_WIDTHS,
  LAYOUT_KEY,
  loadLayout,
  PANES,
  PLAY_MIN,
  playFromPixels,
  playPixels,
  playPreset,
  WIDTH_LIMITS,
  type Layout,
  type PaneId,
} from "../../layout";
import { ALICE, FIRST_ROOM, MERLIN } from "../../mock/server";
import { mockServer, sent, startIn, verbNamed } from "../../test/helpers";

/** Persisted layout shape including legacy pane keys (`browse`, `gallery`, `players`). */
type Remembered = {
  shown?: Partial<Record<PaneId | "browse" | "gallery" | "players", boolean>>;
  left?: number | null;
  right?: number | null;
  play?: unknown;
};

/** Renders the app in build mode as `who` with optional persisted layout, waiting for connection. */
async function building(who: "alice" | "merlin" = "alice", remembered?: Remembered) {
  startIn("build");
  if (remembered) localStorage.setItem(LAYOUT_KEY, JSON.stringify(remembered));
  const server = mockServer({ loggedIn: who });
  render(<App />);
  await within((await screen.findAllByRole("banner"))[0]).findByText("Connected"); // check banner status because Console may be hidden
  return server;
}

/** Returns visible pane section labels in DOM order. */
const columns = () =>
  screen
    .getAllByRole("region")
    .filter((r) => r.tagName === "SECTION" && r.id.startsWith("pane-"))
    .map((r) => r.getAttribute("aria-label"));

/** Returns tab labels for the Objects or Editor pane tablist. */
const tabsOf = (list: "Objects pane" | "Editor pane") =>
  within(screen.getByRole("tablist", { name: list }))
    .getAllByRole("tab")
    .map((t) => t.textContent);

async function openMenu() {
  const button = screen.getByRole("button", { name: "Layout" });
  if (button.getAttribute("aria-expanded") !== "true") await userEvent.click(button);
  return screen.getByRole("group", { name: "Layout" });
}

/** Returns the Layout menu checkbox for pane `name`. */
async function paneBox(name: string): Promise<HTMLInputElement> {
  return within(await openMenu()).getByRole("checkbox", { name }) as HTMLInputElement;
}

const stored = (): Layout | null => JSON.parse(localStorage.getItem(LAYOUT_KEY) ?? "null");
/** Returns a tab button from the Objects pane tablist. */
const paneTab = (name: string) =>
  within(screen.getByRole("tablist", { name: "Objects pane" })).getByRole("tab", { name });
const grid = () => document.querySelector<HTMLElement>("[data-columns]")!;

describe("Workspace, its layout", () => {
  it("has a Layout menu with each pane by its column while building, and the text's width alone while playing", async () => {
    startIn("play");
    mockServer({ loggedIn: "alice" });
    render(<App />);
    await screen.findByRole("log", { name: "The world" });
    const playing = await openMenu();
    expect(within(playing).queryAllByRole("checkbox")).toEqual([]);
    expect(within(playing).getAllByRole("group").map((g) => g.querySelector("legend")?.textContent)).toEqual([
      "Text width",
    ]);
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    const menu = await openMenu();
    expect(within(menu).getByRole("group", { name: "Columns" })).toBeDefined();
    expect(
      within(menu)
        .getAllByRole("group")
        .filter((g) => g.querySelector("legend")?.textContent !== "Columns")
        .map((g) => [
          g.querySelector("legend")?.textContent,
          within(g)
            .getAllByRole("checkbox")
            .map((c) => [c.parentElement?.textContent, (c as HTMLInputElement).checked]),
        ]),
    ).toEqual([
      [
        "Left",
        [
          ["Objects", true],
          ["Guide", true],
        ],
      ],
      ["Centre", [["Console", true]]],
      [
        "Right",
        [
          ["Editor", true],
          ["Tasks", true],
        ],
      ],
    ]);
    expect(tabsOf("Objects pane")).toEqual(["Objects", "Guide"]);
  });

  it("shows and hides each pane, and a column goes with the last of its panes", async () => {
    await building();
    await userEvent.click(await paneBox("Guide"));
    expect(tabsOf("Objects pane")).toEqual(["Objects"]);
    await userEvent.click(await paneBox("Guide"));
    expect(tabsOf("Objects pane")).toEqual(["Objects", "Guide"]);
    await userEvent.click(await paneBox("Objects"));
    expect(columns()).toEqual(["Guide", "Console", "Editor"]); // Guide remains in the left column
    await userEvent.click(await paneBox("Guide"));
    expect(columns()).toEqual(["Console", "Editor"]);
    expect(grid().dataset.columns).toBe("centre right");

    await userEvent.click(await paneBox("Tasks"));
    expect(tabsOf("Editor pane")).toEqual(["Editor"]);
    await userEvent.click(await paneBox("Console"));
    expect(columns()).toEqual(["Editor"]);
    // The last remaining visible pane cannot be unchecked.
    expect(await paneBox("Editor")).toHaveProperty("disabled", true);

    await userEvent.click(await paneBox("Objects"));
    expect(columns()).toEqual(["Objects", "Editor"]);
    expect(paneTab("Objects").getAttribute("aria-selected")).toBe("true");
    expect(await paneBox("Editor")).toHaveProperty("disabled", false);
  });

  it("remembers the arrangement, which Build shows again, while playing is the console alone", async () => {
    await building();
    await userEvent.click(await paneBox("Guide"));
    await userEvent.click(await paneBox("Tasks"));
    expect(stored()?.shown).toMatchObject({ guide: false, tasks: false, objects: true, console: true });

    cleanup();
    render(<App />);
    await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    expect(tabsOf("Objects pane")).toEqual(["Objects"]);
    expect(tabsOf("Editor pane")).toEqual(["Editor"]);

    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(columns()).toEqual(["Console"]);
    expect(within(await openMenu()).queryAllByRole("checkbox")).toEqual([]); // play mode hides pane checkboxes
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(tabsOf("Objects pane")).toEqual(["Objects"]);
  });

  it("resets to the arrangement a new browser starts with, and forgets the one remembered", async () => {
    await building("alice", { shown: { guide: false, console: false }, left: 300, right: 700 });
    expect(columns()).toEqual(["Objects", "Editor"]);
    await userEvent.click(within(await openMenu()).getByRole("button", { name: "Reset" }));
    expect(columns()).toEqual(["Objects", "Console", "Editor"]);
    expect(tabsOf("Objects pane")).toEqual(["Objects", "Guide"]);
    expect(localStorage.getItem(LAYOUT_KEY)).toBeNull();
    expect(grid().style.getPropertyValue("--columns")).toBe(
      "minmax(16rem, 22rem) minmax(16rem, 1fr) minmax(24rem, 1.15fr)",
    );
  });

  it("closes the menu with Esc, or a click elsewhere", async () => {
    await building();
    await openMenu();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("group", { name: "Layout" })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Layout" }));
    await openMenu();
    await userEvent.click(screen.getByRole("log", { name: "The world" }));
    expect(screen.queryByRole("group", { name: "Layout" })).toBeNull();
  });

  it("shows the guide in the left column, fetched once it is chosen", async () => {
    const server = await building();
    expect(sent(server, "GET", "/guide/index.json")).toHaveLength(0);
    await userEvent.click(screen.getByRole("tab", { name: "Guide" }));
    const guide = await screen.findByRole("article", { name: "The guides" });
    expect(within(guide).getByRole("link", { name: "Getting started" })).toBeDefined();
    await userEvent.click(within(guide).getByRole("link", { name: "Building" }));
    expect(await screen.findByRole("article", { name: "Building" })).toBeDefined();
    // Guide preserves its current article while switching tabs.
    await userEvent.click(paneTab("Objects"));
    await userEvent.click(screen.getByRole("tab", { name: "Guide" }));
    expect(screen.getByRole("article", { name: "Building" })).toBeDefined();
  });

  it("has Admin in the menu for whoever administers", async () => {
    await building("merlin");
    await screen.findByRole("tab", { name: "Admin" });
    expect(within(await openMenu()).queryByRole("checkbox", { name: "Players" })).toBeNull();
    await userEvent.click(await paneBox("Admin"));
    expect(screen.queryByRole("tab", { name: "Admin" })).toBeNull();
    expect(stored()?.shown).toMatchObject({ admin: false });
    expect(stored()?.shown).not.toHaveProperty("players");
    await userEvent.click(await paneBox("Admin"));
    expect(screen.getByRole("tab", { name: "Admin" }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tabpanel", { name: "Admin" }).id).toBe("panel-admin");
    expect(await screen.findByRole("heading", { level: 2, name: "Admin" })).toBeDefined();
  });

  it("hides Admin where an arrangement from before it hid Players", async () => {
    await building("merlin", { shown: { players: false, tasks: false } });
    await screen.findByRole("tablist", { name: "Editor pane" });
    expect(tabsOf("Editor pane")).toEqual(["Editor"]);
    expect(await paneBox("Admin")).toHaveProperty("checked", false);
    await userEvent.click(await paneBox("Admin"));
    expect(tabsOf("Editor pane")).toEqual(["Editor", "Admin"]);
  });

  it("shows a hidden editor again to open a verb, and a hidden browser to show an object", async () => {
    const server = await building("merlin", { shown: { editor: false, tasks: false, objects: false } });
    const players = await screen.findByRole("tabpanel", { name: "Admin" });
    expect(columns()).toEqual(["Guide", "Console", "Admin"]); // right column shows Admin alone
    // Clicking an object chip in Admin un-hides Objects and opens that object directly.
    await userEvent.click(await within(players).findByRole("button", { name: `#${ALICE} Alice` }));
    const alice = await screen.findByRole("article", { name: `Alice (#${ALICE})` });
    expect(stored()?.shown.objects).toBe(true);
    expect(sent(server, "GET", `/api/objects/${MERLIN}`)).toHaveLength(0); // skips fetching Merlin's default room first
    // Opening a verb un-hides the Editor pane.
    await userEvent.click(
      within(within(alice).getByRole("region", { name: "Verbs" })).getByRole("button", { name: verbNamed("inventory") }),
    );
    expect(await screen.findByRole("textbox", { name: /^Source of #\d+\.inventory$/ })).toBeDefined();
    expect(columns()).toEqual(["Objects", "Console", "Editor"]);
    expect(tabsOf("Editor pane")).toEqual(["Editor", "Admin"]);
  });
});

describe("Workspace, an arrangement remembered from before the objects pane", () => {
  it("shows Objects where it showed Browse or Gallery, and remembers it so", async () => {
    await building("alice", { shown: { browse: true, gallery: false, tasks: false } });
    expect(tabsOf("Objects pane")).toEqual(["Objects", "Guide"]);
    expect(tabsOf("Editor pane")).toEqual(["Editor"]);
    expect(await paneBox("Objects")).toHaveProperty("checked", true);
    expect(within(await openMenu()).queryByRole("checkbox", { name: "Gallery" })).toBeNull();
    // Saving persists the migrated `objects` key and drops legacy keys.
    await userEvent.click(await paneBox("Guide"));
    expect(stored()?.shown).toEqual({
      objects: true,
      guide: false,
      console: true,
      editor: true,
      tasks: false,
      admin: true,
    });
  });

  it("hides Objects where it hid both", async () => {
    await building("alice", { shown: { browse: false, gallery: false } });
    expect(columns()).toEqual(["Guide", "Console", "Editor"]);
    expect(await paneBox("Objects")).toHaveProperty("checked", false);
    await userEvent.click(await paneBox("Objects"));
    expect(tabsOf("Objects pane")).toEqual(["Objects", "Guide"]);
    expect(await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` })).toBeDefined();
  });
});

describe("Workspace, resizing its columns", () => {
  const edge = (side: "left" | "right") => screen.getByRole("separator", { name: `Resize the ${side} column` });

  it("resizes a side column with the arrow keys, and remembers it", async () => {
    await building();
    const left = edge("left");
    expect(left.getAttribute("aria-valuenow")).toBe(String(DEFAULT_WIDTHS.left));
    fireEvent.keyDown(left, { key: "ArrowRight" });
    expect(stored()?.left).toBe(DEFAULT_WIDTHS.left + 16);
    fireEvent.keyDown(left, { key: "ArrowRight", shiftKey: true });
    expect(stored()?.left).toBe(DEFAULT_WIDTHS.left + 80);
    // Moving the right column's edge left widens it.
    fireEvent.keyDown(edge("right"), { key: "ArrowLeft" });
    expect(stored()?.right).toBe(DEFAULT_WIDTHS.right + 16);
    expect(grid().style.getPropertyValue("--columns")).toBe(
      `${DEFAULT_WIDTHS.left + 80}px minmax(16rem, 1fr) ${DEFAULT_WIDTHS.right + 16}px`,
    );
    fireEvent.keyDown(left, { key: "Home" });
    expect(stored()?.left).toBe(WIDTH_LIMITS.left.min);

    cleanup();
    render(<App />);
    await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    expect(grid().style.getPropertyValue("--columns")).toBe(
      `${WIDTH_LIMITS.left.min}px minmax(16rem, 1fr) ${DEFAULT_WIDTHS.right + 16}px`,
    );
    expect(edge("left").getAttribute("aria-valuenow")).toBe(String(WIDTH_LIMITS.left.min));
  });

  it("resizes a side column by dragging its edge, remembered once dropped, and gives it its first width on a double-click", async () => {
    await building();
    fireEvent.pointerDown(edge("left"), { clientX: 400, button: 0 });
    fireEvent.pointerMove(window, { clientX: 460 });
    expect(grid().style.getPropertyValue("--columns")).toMatch(new RegExp(`^${DEFAULT_WIDTHS.left + 60}px `));
    expect(stored()).toBeNull(); // not persisted until pointerup
    expect(document.documentElement.dataset.resizing).toBe("true");
    fireEvent.pointerUp(window, { clientX: 470 });
    expect(stored()?.left).toBe(DEFAULT_WIDTHS.left + 70);
    expect(document.documentElement.dataset.resizing).toBeUndefined();
    fireEvent.pointerMove(window, { clientX: 900 }); // pointerup ended the drag; further moves are ignored
    expect(stored()?.left).toBe(DEFAULT_WIDTHS.left + 70);

    fireEvent.pointerDown(edge("right"), { clientX: 1000, button: 0 });
    fireEvent.pointerUp(window, { clientX: 2000 });
    expect(stored()?.right).toBe(WIDTH_LIMITS.right.min); // clamped to minimum width when dragged past the right edge

    fireEvent.doubleClick(edge("left"));
    expect(stored()?.left).toBeNull();
    expect(grid().style.getPropertyValue("--columns")).toBe(
      `minmax(16rem, 22rem) minmax(16rem, 1fr) ${WIDTH_LIMITS.right.min}px`,
    );
    // Enter resets width like double-click.
    fireEvent.keyDown(edge("right"), { key: "Enter" });
    expect(stored()?.right).toBeNull();
  });

  it("has an edge only where there is something beside it to give room", async () => {
    await building("alice", { shown: { console: false } });
    expect(columns()).toEqual(["Objects", "Editor"]);
    expect(screen.getAllByRole("separator").map((s) => s.getAttribute("aria-label"))).toEqual([
      "Resize the left column",
    ]); // right column fills the remaining space
    expect(grid().style.getPropertyValue("--columns")).toBe("minmax(16rem, 22rem) minmax(0, 1fr)");
  });
});

describe("Workspace, the width of the console's text while playing", () => {
  /** Renders the app in play mode at `width` with optional persisted layout. */
  async function playing(remembered?: Remembered, width = 1600) {
    vi.stubGlobal("innerWidth", width);
    startIn("play");
    if (remembered) localStorage.setItem(LAYOUT_KEY, JSON.stringify(remembered));
    const server = mockServer({ loggedIn: "alice" });
    render(<App />);
    await within(await screen.findByRole("log", { name: "The world" })).findByText(/^Connected as/);
    return server;
  }

  /** Returns the `--play` CSS variable value on the pane grid. */
  const column = () => grid().style.getPropertyValue("--play");
  /** Formats the expected CSS calc expression for `rem` of text plus horizontal gutters. */
  const text = (rem: number) => `calc(${rem}rem + 2 * var(--gutter))`;
  /** Converts a text width in rem to expected column pixels (16px rem + 32px gutters). */
  const px = (rem: number) => String(rem * 16 + 2 * 16);
  /** Reads text-width radio options from the Layout menu as `[label, size, checked]`. */
  const widths = async () =>
    within(await openMenu())
      .getAllByRole("radio")
      .map((r) => [
        r.parentElement?.textContent,
        document.getElementById(r.getAttribute("aria-describedby") ?? "")?.textContent,
        (r as HTMLInputElement).checked,
      ]);
  /** Returns the currently selected text-width option(s) as `"Label, size"`. */
  const chosen = async () =>
    (await widths()).filter(([, , checked]) => checked).map(([name, size]) => `${name}, ${size}`);
  const choose = async (name: string) => userEvent.click(within(await openMenu()).getByRole("radio", { name }));
  /** Returns the play-mode text-width resize grip separator. */
  const grip = () => screen.getByRole("separator", { name: "Text width" });

  it("offers Narrow, Comfortable, Wide and Full, marks the one chosen, and remembers it", async () => {
    await playing();
    expect(await widths()).toEqual([
      ["Narrow", "36rem", false],
      ["Comfortable", "50rem", true],
      ["Wide", "66rem", false],
      ["Full", "the window", false],
    ]);
    expect(column()).toBe(text(50));
    expect(grip().getAttribute("aria-valuenow")).toBe(px(50));

    await choose("Wide");
    expect(column()).toBe(text(66));
    expect(await chosen()).toEqual(["Wide, 66rem"]);
    expect(stored()?.play).toBe("wide");
    expect(grip().getAttribute("aria-valuetext")).toBe("Wide, 66rem");
    await choose("Full");
    expect(column()).toBe("none"); // Full removes the max-width cap
    expect(stored()?.play).toBe("full");
    expect(grip().getAttribute("aria-valuenow")).toBe("1600");

    // Choice persists across reloads; switching to build mode hides the play grip.
    cleanup();
    render(<App />);
    await screen.findByRole("log", { name: "The world" });
    expect(column()).toBe("none");
    expect(await chosen()).toEqual(["Full, the window"]);
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(column()).toBe("");
    expect(screen.queryAllByRole("separator", { name: "Text width" })).toEqual([]);
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(column()).toBe("none");
  });

  it("has one grip, at the right of the command line's field, and no edges at the column's sides", async () => {
    await playing();
    const field = screen.getByRole("textbox", { name: "Command" });
    expect(grip().previousElementSibling).toBe(field); // grip sits inline after the command input
    expect(field.closest("form")!.contains(grip())).toBe(true);
    expect(grip().querySelector("svg")?.getAttribute("aria-hidden")).toBe("true"); // decorative grip icon
    expect(grip().tabIndex).toBe(0);
    expect(grip().getAttribute("aria-orientation")).toBe("vertical");
    expect(screen.getAllByRole("separator")).toEqual([grip()]);
  });

  it("resizes the column about its centre with the grip, keeps it, and calls a width of its own Custom", async () => {
    await playing();
    fireEvent.pointerDown(grip(), { clientX: 1200, button: 0 });
    fireEvent.pointerMove(window, { clientX: 1240 });
    expect(column()).toBe(text(55)); // +40px drag doubles to +80px (5rem) because resize is symmetric
    expect(stored()).toBeNull(); // not persisted until pointerup
    fireEvent.pointerUp(window, { clientX: 1240 });
    expect(stored()?.play).toBe(55);
    expect(await chosen()).toEqual(["Custom, 55rem"]);
    expect(grip().getAttribute("aria-valuetext")).toBe("Custom, 55rem");

    // Dragging left narrows symmetrically.
    fireEvent.pointerDown(grip(), { clientX: 1240, button: 0 });
    fireEvent.pointerUp(window, { clientX: 1200 });
    expect(stored()?.play).toBe(50);
    expect(await chosen()).toEqual(["Comfortable, 50rem"]); // matches the Comfortable preset
    fireEvent.pointerDown(grip(), { clientX: 1200, button: 0 });
    fireEvent.pointerUp(window, { clientX: 1228 });
    expect(stored()?.play).toBe(53.5);
    expect(column()).toBe(text(53.5));

    // Custom width persists across reload.
    cleanup();
    render(<App />);
    await screen.findByRole("log", { name: "The world" });
    expect(column()).toBe(text(53.5));
    expect(grip().getAttribute("aria-valuetext")).toBe("Custom, 53.5rem");

    // Clamps at PLAY_MIN on the low end and snaps to "full" at window width.
    fireEvent.pointerDown(grip(), { clientX: 1000, button: 0 });
    fireEvent.pointerUp(window, { clientX: 0 });
    expect(stored()?.play).toBe(PLAY_MIN);
    fireEvent.pointerDown(grip(), { clientX: 800, button: 0 });
    fireEvent.pointerUp(window, { clientX: 1600 });
    expect(stored()?.play).toBe("full");
    expect(await chosen()).toEqual(["Full, the window"]);
    // Double-click resets to Comfortable.
    fireEvent.doubleClick(grip());
    expect(stored()?.play).toBe("comfortable");
    expect(column()).toBe(text(50));
  });

  it("resizes the column with the arrow keys on the grip, and marks a preset it comes to", async () => {
    await playing();
    const at = grip();
    fireEvent.keyDown(at, { key: "ArrowRight" });
    expect(stored()?.play).toBe(52); // +1rem per side (+2rem total)
    fireEvent.keyDown(at, { key: "ArrowRight" });
    expect(stored()?.play).toBe(54);
    fireEvent.keyDown(at, { key: "ArrowLeft", shiftKey: true });
    expect(stored()?.play).toBe(46); // Shift+ArrowLeft steps -4rem per side (-8rem total)
    for (let i = 0; i < 5; i++) fireEvent.keyDown(at, { key: "ArrowLeft" });
    expect(stored()?.play).toBe(36);
    expect(await chosen()).toEqual(["Narrow, 36rem"]);

    // Home and End snap to minimum and full widths.
    fireEvent.keyDown(at, { key: "Home" });
    expect(stored()?.play).toBe(PLAY_MIN);
    expect(grip().getAttribute("aria-valuenow")).toBe(px(PLAY_MIN));
    expect(grip().getAttribute("aria-valuemin")).toBe(px(PLAY_MIN));
    expect(grip().getAttribute("aria-valuemax")).toBe("1600");
    fireEvent.keyDown(grip(), { key: "End" });
    expect(stored()?.play).toBe("full");
    fireEvent.keyDown(grip(), { key: "ArrowLeft" }); // stepping left from Full narrows from window width
    expect(stored()?.play).toBe((1600 - 32 - 32) / 16);
    // Enter resets to Comfortable.
    fireEvent.keyDown(grip(), { key: "Enter" });
    expect(stored()?.play).toBe("comfortable");
  });

  it("goes back to Comfortable with Reset width, keeping the rest; and Reset, building, resets it too", async () => {
    await playing({ shown: { guide: false }, left: 300, play: 40 });
    expect(column()).toBe(text(40));
    expect(await chosen()).toEqual(["Custom, 40rem"]);
    await userEvent.click(within(await openMenu()).getByRole("button", { name: "Reset width" }));
    expect(await chosen()).toEqual(["Comfortable, 50rem"]);
    expect(column()).toBe(text(50));
    expect(stored()).toMatchObject({ shown: { guide: false, objects: true }, left: 300, play: "comfortable" });

    await choose("Wide");
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    await userEvent.click(within(await openMenu()).getByRole("button", { name: "Reset" }));
    expect(localStorage.getItem(LAYOUT_KEY)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(column()).toBe(text(50));
    expect(await chosen()).toEqual(["Comfortable, 50rem"]);
  });

  it("is Comfortable where the arrangement remembered has no width", async () => {
    await playing({ shown: { guide: false }, left: 300 });
    expect(column()).toBe(text(50));
    expect(await chosen()).toEqual(["Comfortable, 50rem"]);
  });

  it("is as wide as a narrow screen, whatever was chosen, with no grip and no width to choose", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query === "(max-width: 1000px)",
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    await playing({ play: "wide" }, 800);
    expect(column()).toBe(""); // narrow screens defer to stylesheet full width
    expect(screen.queryAllByRole("separator")).toEqual([]);
    expect(screen.queryByRole("button", { name: "Layout" })).toBeNull();
    // Build mode still shows pane toggles, and the saved play width is preserved for wider screens.
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(within(await openMenu()).getAllByRole("checkbox").length).toBeGreaterThan(0);
    expect(loadLayout().play).toBe("wide");
  });
});

describe("the play column, in pixels", () => {
  it("reckons in the page's rem and gutters, so that bigger text keeps its width in rem", () => {
    const bigger = { rem: 20, gutter: 16, room: 1600 };
    expect(playPixels("comfortable", bigger)).toBe(50 * 20 + 32);
    expect(playFromPixels(50 * 20 + 32, bigger)).toBe(50);
    expect(playFromPixels(50 * 20 + 32 + 11, bigger)).toBe(50.5); // rounds to nearest 0.25rem
    expect(playPixels("wide", { ...bigger, room: 1200 })).toBe(1200); // clamped to available room width
    expect(playFromPixels(1200, { ...bigger, room: 1200 })).toBe("full");
    expect(playPreset(66)).toBe("wide");
    expect(playPreset(66.25)).toBeNull();
  });
});

describe("loadLayout", () => {
  it("takes a width of text it knows, or one dragged to, and Comfortable for anything else", () => {
    const play = (value: unknown) => {
      localStorage.setItem(LAYOUT_KEY, JSON.stringify({ play: value }));
      return loadLayout().play;
    };
    expect(play("wide")).toBe("wide");
    expect(play("full")).toBe("full");
    expect(play(41.3)).toBe(41.25); // rounds to nearest 0.25rem
    expect(play(5)).toBe(PLAY_MIN);
    expect(play("huge")).toBe("comfortable");
    expect(play(null)).toBe("comfortable");
    expect(play(undefined)).toBe("comfortable"); // missing key
  });

  it("takes what makes sense of what was remembered, and the default for the rest", () => {
    localStorage.setItem(LAYOUT_KEY, JSON.stringify({ shown: { tasks: false, guide: "no", bogus: true }, left: 5 }));
    expect(loadLayout()).toEqual({
      shown: { objects: true, guide: true, console: true, editor: true, tasks: false, admin: true },
      left: WIDTH_LIMITS.left.min,
      right: null,
      play: "comfortable", // default play width
      exits: true, // default exits bar enabled
      columns: "auto", // default responsive column count
      side: null, // no remembered side tab
    });
    localStorage.setItem(LAYOUT_KEY, "not JSON");
    expect(loadLayout().shown.console).toBe(true);
    const nothing = { objects: false, guide: false, console: false, editor: false, tasks: false };
    localStorage.setItem(LAYOUT_KEY, JSON.stringify({ shown: nothing }));
    expect(loadLayout().shown.console).toBe(true); // ensures at least Console stays visible
  });

  it("shows Objects where an arrangement from before it showed Browse or Gallery", () => {
    const objects = (shown: Record<string, unknown>) => {
      localStorage.setItem(LAYOUT_KEY, JSON.stringify({ shown }));
      return loadLayout().shown.objects;
    };
    expect(objects({ browse: true, gallery: false })).toBe(true);
    expect(objects({ browse: false, gallery: true })).toBe(true);
    expect(objects({ browse: false, gallery: false, guide: true })).toBe(false);
    expect(objects({ gallery: false })).toBe(false); // only legacy key present
    expect(objects({ browse: "no", gallery: 1 })).toBe(true); // invalid legacy values fall back to default
    expect(objects({ objects: true, browse: false, gallery: false })).toBe(true); // explicit `objects` key takes precedence
    const nothing = { browse: false, gallery: false, guide: false, console: false, editor: false, tasks: false };
    localStorage.setItem(LAYOUT_KEY, JSON.stringify({ shown: nothing }));
    expect(loadLayout().shown.console).toBe(true); // ensures Console stays visible even when all legacy keys are false
    expect(Object.keys(loadLayout().shown)).toEqual(PANES.map((p) => p.id)); // strips unrecognized legacy keys
  });

  it("takes Players, as Admin was called, for Admin, unless it says Admin itself", () => {
    const admin = (shown: Record<string, unknown>) => {
      localStorage.setItem(LAYOUT_KEY, JSON.stringify({ shown }));
      return loadLayout().shown.admin;
    };
    expect(admin({ players: false })).toBe(false);
    expect(admin({ players: true })).toBe(true);
    expect(admin({})).toBe(true); // default
    expect(admin({ players: "no" })).toBe(true); // invalid value falls back to default
    expect(admin({ admin: true, players: false })).toBe(true); // explicit `admin` key takes precedence over legacy `players`
    expect(admin({ admin: false, players: true })).toBe(false);
    localStorage.setItem(LAYOUT_KEY, JSON.stringify({ shown: { players: false } }));
    expect(loadLayout().shown).not.toHaveProperty("players");
  });

  it("is the default where storage is refused", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("refused");
    });
    expect(loadLayout().shown.objects).toBe(true);
  });
});
