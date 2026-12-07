// Tests lazy loading and idle prefetching of `buildChunk` (Objects, Guide, and Tasks panes).
// Covers loading placeholders, pending navigation targets, load-failure reload UI, and idle prefetch gating.
// Each test resets modules (`fresh`) to simulate a cold page load.

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ALICE, FIRST_ROOM, ROCK, type MockServer } from "../../mock/server";
import type { NamePart } from "../../moot";
import { atWidth, codeView, mockServer, openAt, startIn } from "../../test/helpers";
import type { Mode } from "./Workspace";

// Controls build-pane chunk resolution, simulated load failures, fetch counts, and page reload spies.
const chunk = {
  state: { asked: 0, fails: 0, here: Promise.resolve(), release: () => {}, reloaded: 0 },
  /** Defers build-pane chunk resolution until `release()` is called. */
  hold() {
    chunk.state.here = new Promise<void>((resolve) => (chunk.state.release = resolve));
  },
};

// Captures requestIdleCallback registrations so tests can trigger idle prefetch explicitly.
let idle: { run: () => void; timeout?: number; cancelled?: boolean }[] = [];
const waiting = () => idle.filter((i) => !i.cancelled);

beforeEach(() => {
  Object.assign(chunk.state, { asked: 0, fails: 0, here: Promise.resolve(), release: () => {}, reloaded: 0 });
  idle = [];
  vi.stubGlobal("requestIdleCallback", (run: () => void, options?: { timeout?: number }) => {
    idle.push({ run, timeout: options?.timeout });
    return idle.length;
  });
  vi.stubGlobal("cancelIdleCallback", (id: number) => (idle[id - 1].cancelled = true));
});

const OPENING = "Opening…";
const rock: NamePart = { id: ROCK, name: "a grey rock", kind: "thing" };

/** Resets Vitest module cache and re-applies build-pane chunk mocks for a clean page load. */
function freshModules() {
  vi.resetModules();
  vi.doMock("../buildPanes", async (importOriginal) => {
    chunk.state.asked += 1;
    if (chunk.state.fails > 0) {
      chunk.state.fails -= 1;
      throw new Error("Failed to fetch dynamically imported module");
    }
    await chunk.state.here;
    return importOriginal();
  });
  vi.doMock("../../buildChunk", async (importOriginal) => ({
    ...(await importOriginal<typeof import("../../buildChunk")>()),
    reloadPage: () => void (chunk.state.reloaded += 1),
  }));
}

/** Imports a fresh copy of App after resetting module state. */
async function fresh() {
  freshModules();
  return (await import("../../App")).App;
}

/** Renders a fresh App as Alice in `mode` (or saved mode if null) and waits for WebSocket connection. */
async function connected(mode: Mode | null, { programmer = true, before = (_: MockServer) => {} } = {}) {
  if (mode) startIn(mode);
  const server = mockServer({ loggedIn: "alice", roomEvents: true });
  if (!programmer) server.grants.set(ALICE, []);
  before(server);
  const App = await fresh();
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  const command = screen.getByRole("textbox", { name: "Command" });
  return { server, log, command };
}

/** Returns the pane grid's `data-columns` attribute and `--columns` CSS variable. */
const grid = () => {
  const box = document.querySelector<HTMLElement>("[data-columns]")!;
  return [box.dataset.columns, box.style.getPropertyValue("--columns")];
};
/** Returns the panel element for a build pane by ID. */
const panel = (id: "objects" | "guide" | "tasks") => document.getElementById(`panel-${id}`)!;
/** Returns a tab button within the Objects or Editor pane tablist. */
const paneTab = (column: "Objects pane" | "Editor pane", name: string) =>
  within(screen.getByRole("tablist", { name: column })).getByRole("tab", { name });

describe("the Build view's panes, while their chunk loads", () => {
  it("keep their places on a desktop, saying they are opening, then show, the focus where it was", async () => {
    atWidth(1440);
    const { command } = await connected("play");
    chunk.hold();
    expect(chunk.state.asked).toBe(0); // play mode does not fetch build panes
    await userEvent.click(command);
    await userEvent.keyboard("{Control>}b{/Control}");
    // Objects shows a loading placeholder while Console and Editor remain ready and command focus stays put.
    expect(within(panel("objects")).getByText(OPENING).className).toMatch(/loading/);
    expect(within(panel("objects")).queryByRole("alert")).toBeNull();
    expect(screen.getByRole("region", { name: "Editor" })).toBeDefined();
    expect(document.activeElement).toBe(command);
    await waitFor(() => expect(chunk.state.asked).toBe(1));
    const columns = grid();
    expect(columns[0]).toBe("left centre right");

    act(() => chunk.state.release());
    const view = await within(panel("objects")).findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    expect(within(panel("objects")).getByRole("combobox", { name: "Search objects" })).toBeDefined();
    expect(view).toBeDefined();
    expect(screen.queryByText(OPENING)).toBeNull();
    expect(document.activeElement).toBe(command);
    expect(grid()).toEqual(columns); // column widths stay unchanged after load

    // Tasks and Guide share the same chunk and open immediately.
    await userEvent.click(paneTab("Editor pane", "Tasks"));
    expect(within(panel("tasks")).queryByText(OPENING)).toBeNull();
    expect(await within(panel("tasks")).findByText(/tasks$/)).toBeDefined();
    await userEvent.click(paneTab("Objects pane", "Guide"));
    expect(within(panel("guide")).getByRole("link", { name: "Open in a tab" })).toBeDefined();
    expect(chunk.state.asked).toBe(1);
  });

  it("keep their places on a phone, and the Build button there opens no keyboard, before or after", async () => {
    atWidth(390, "coarse");
    const { command } = await connected("play");
    chunk.hold();
    const build = screen.getByRole("button", { name: "Build" });
    fireEvent.pointerDown(build, { pointerType: "touch" });
    fireEvent.pointerUp(build, { pointerType: "touch" });
    fireEvent.click(build, { detail: 1 });
    expect(build.getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement).not.toBe(command);
    await waitFor(() => expect(chunk.state.asked).toBe(1)); // opening build mode starts loading the chunk even while Console is active

    // Switching to Objects in single-pane mode shows the placeholder, then the loaded pane.
    const columnTabs = screen.getByRole("tablist", { name: "Panes" });
    await userEvent.click(within(columnTabs).getByRole("tab", { name: "Objects" }));
    expect(within(panel("objects")).getByText(OPENING)).toBeDefined();
    expect(screen.getByRole("region", { name: "Objects" }).dataset.active).toBe("true");
    const columns = grid();
    act(() => chunk.state.release());
    expect(await within(panel("objects")).findByRole("combobox", { name: "Search objects" })).toBeDefined();
    expect(screen.getByRole("region", { name: "Objects" }).dataset.active).toBe("true");
    expect(grid()).toEqual(columns);
    expect(document.activeElement).not.toBe(command);
  });

  it("show the object a name's menu opened from play, Open in Objects, once the Objects pane has loaded", async () => {
    const { server, log } = await connected("play");
    chunk.hold();
    const text = "You see a grey rock.";
    act(() => server.socket.emit({ type: "text", run: 47, text, parts: ["You see ", rock, "."] }));
    const block = await within(log).findByText((_, el) => el?.tagName === "P" && el.textContent === text);
    await userEvent.click(within(block).getByRole("button"));
    const menu = screen.getByRole("menu", { name: `a grey rock thing #${ROCK}` });
    await userEvent.click(within(menu).getByRole("menuitem", { name: "More…" }));
    await userEvent.click(within(menu).getByRole("menuitem", { name: "Open in Objects" }));
    expect(screen.getByRole("button", { name: "Build" }).getAttribute("aria-pressed")).toBe("true");
    expect(within(panel("objects")).getByText(OPENING)).toBeDefined();

    act(() => chunk.state.release());
    // Pending target (ROCK) takes precedence over the default current room.
    expect(await within(panel("objects")).findByRole("article", { name: `a grey rock (#${ROCK})` })).toBeDefined();
    expect(within(panel("objects")).queryByRole("article", { name: /The First Room/ })).toBeNull();
    expect(location.hash).toBe(`#${ROCK}`);
  });

  it("show the object the page's address names, #N, once the Objects pane has loaded", async () => {
    chunk.hold();
    openAt(`/#${ROCK}`);
    await connected("build");
    expect(within(panel("objects")).getByText(OPENING)).toBeDefined();
    act(() => chunk.state.release());
    expect(await within(panel("objects")).findByRole("article", { name: `a grey rock (#${ROCK})` })).toBeDefined();
  });

  it("leave the editor as it was: an error's verb opens while they load, and so does a verb the Tasks pane links", async () => {
    const { log, command } = await connected("play", {
      before: (server) => {
        server.tasks.push({ id: 30, kind: "suspended", object: FIRST_ROOM, verb: "fumble", owner: ALICE, at: null });
      },
    });
    chunk.hold();
    await userEvent.type(command, "fumble{Enter}");
    await userEvent.click(await within(log).findByRole("button", { name: `Open #${FIRST_ROOM}.fumble at line 4` }));
    expect(await codeView(`Source of #${FIRST_ROOM}.fumble`)).toBeDefined();
    expect(within(panel("objects")).getByText(OPENING)).toBeDefined();

    // Switching to Tasks while loading shows the placeholder, then loads its list and verb links.
    await userEvent.click(paneTab("Editor pane", "Tasks"));
    expect(within(panel("tasks")).getByText(OPENING)).toBeDefined();
    act(() => chunk.state.release());
    const row = await within(panel("tasks")).findByRole("listitem", { name: "Task 30" });
    await userEvent.click(within(row).getByRole("button", { name: `#${FIRST_ROOM}.fumble` }));
    await waitFor(() => expect(paneTab("Editor pane", "Editor").getAttribute("aria-selected")).toBe("true"));
    expect(await codeView(`Source of #${FIRST_ROOM}.fumble`)).toBeDefined();
    expect(chunk.state.asked).toBe(1);
  });
});

describe("the Build view's panes, when their chunk did not load", () => {
  it("say so, with Reload, which loads the page again; and the page loaded again has them", async () => {
    chunk.state.fails = 1;
    await connected("build");
    const said = await within(panel("objects")).findByRole("alert");
    expect(said.textContent).toBe("The Objects pane did not load. Reload the page to try again.");
    await userEvent.click(paneTab("Editor pane", "Tasks"));
    expect(within(panel("tasks")).getByRole("alert").textContent).toBe(
      "The Tasks pane did not load. Reload the page to try again.",
    );
    await userEvent.click(within(panel("tasks")).getByRole("button", { name: "Reload" }));
    expect(chunk.state.reloaded).toBe(1);
    expect(chunk.state.asked).toBe(1); // chunk load is not retried automatically; Reload triggers a full reload

    // Reloading the page recovers build mode and loads the panes.
    cleanup();
    await connected(null);
    expect(await within(panel("objects")).findByRole("combobox", { name: "Search objects" })).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(chunk.state.asked).toBe(2);
  });
});

describe("the Build view's panes, fetched ahead", () => {
  it("are fetched once the browser is idle for a programmer playing, and the Build view then opens at once", async () => {
    await connected("play");
    expect(chunk.state.asked).toBe(0);
    expect(waiting()).toHaveLength(1);
    expect(waiting()[0].timeout).toBe(5000); // fallback timeout if browser never becomes idle
    act(() => waiting()[0].run());
    await waitFor(() => expect(chunk.state.asked).toBe(1));
    await act(() => chunk.state.here);

    // Build mode opens immediately with no loading placeholder rendered.
    const said: string[] = [];
    const watch = new MutationObserver((records) => {
      for (const node of records.flatMap((r) => [...r.addedNodes])) said.push(node.textContent ?? "");
    });
    watch.observe(document.body, { childList: true, subtree: true });
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(within(panel("objects")).getByRole("combobox", { name: "Search objects" })).toBeDefined();
    watch.disconnect();
    expect(said.filter((text) => text.includes(OPENING))).toEqual([]);
    expect(said.some((text) => text.includes("Can make from"))).toBe(true); // confirms ObjectBrowser rendered
    expect(chunk.state.asked).toBe(1);
  });

  it("are fetched for a player who does not program once they have built in this browser, playing now", async () => {
    await connected("play", { programmer: false }); // persisted mode indicates the player has previously used build mode
    expect(waiting()).toHaveLength(1);
  });

  it("are not fetched for a player who does not program and has not built here, until the Build view opens", async () => {
    localStorage.clear();
    await connected(null, { programmer: false });
    await new Promise((r) => setTimeout(r, 50));
    expect([idle.length, chunk.state.asked]).toEqual([0, 0]);
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    await waitFor(() => expect(chunk.state.asked).toBe(1));
    expect(await within(panel("objects")).findByRole("combobox", { name: "Search objects" })).toBeDefined();
  });

  it("are fetched after a while where the browser does not say when it is idle", async () => {
    vi.stubGlobal("requestIdleCallback", undefined);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      freshModules();
      const { prefetchBuildPanes, IDLE_FALLBACK } = await import("../../buildChunk");
      prefetchBuildPanes();
      vi.advanceTimersByTime(IDLE_FALLBACK - 1);
      expect(chunk.state.asked).toBe(0);
      vi.advanceTimersByTime(1);
    } finally {
      vi.useRealTimers();
    }
    await waitFor(() => expect(chunk.state.asked).toBe(1));
  });
});
