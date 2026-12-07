import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { ALICE, CHATTERBOX, FIRST_ROOM, MERLIN, PET, PLAYER, ROCK, ROOM } from "../../mock/server";
import { GUIDE_TAB, TERMS_PATH } from "../../moot";
import {
  atWidth,
  chooseInGallery,
  clickPrevented,
  codeView,
  cssMedia,
  cssRule,
  logOut,
  make,
  mockServer,
  recycleIn,
  rowAction,
  searchAndChoose,
  sent,
  setCode,
  startIn,
  stylesheet,
  verbNamed,
  withoutRoutes,
} from "../../test/helpers";
import { NOTHING_OPEN } from "../editor/VerbEditor";
import { BUILD_HINT, EDITOR_KEY, GUIDE, MODE_KEY, shortStatus, type Mode } from "./Workspace";
import styles from "./Workspace.module.css";

/** Renders the app as `who` in `mode` and waits for WebSocket connection. */
async function connected(who: "alice" | "merlin", mode: Mode = "build") {
  startIn(mode);
  const server = mockServer({ loggedIn: who });
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(/^Connected as/);
  // Use the first banner (Testing Library also treats the ObjectBrowser article header as a banner).
  return { server, log, banner: screen.getAllByRole("banner")[0] };
}

/** Returns a tab button in the Objects pane tablist. */
const paneTab = (name: string) =>
  within(screen.getByRole("tablist", { name: "Objects pane" })).getByRole("tab", { name });
/** Returns a tab button in the Editor pane tablist. */
const editorTab = (name: string) =>
  within(screen.getByRole("tablist", { name: "Editor pane" })).getByRole("tab", { name });
/** Returns a column tab button in the narrow-screen Panes tablist. */
const columnTab = (name: string) => within(screen.getByRole("tablist", { name: "Panes" })).getByRole("tab", { name });

/** Selects `name` in the gallery, clicks "Create from this", and returns the creation form. */
async function createFrom(name: string, id: number) {
  await chooseInGallery(`${name} #${id}`);
  const prototype = await screen.findByRole("article", { name: `${name} (#${id})` });
  await userEvent.click(within(prototype).getByRole("button", { name: "Create from this" }));
  return screen.getByRole("form", { name: `New ${name}` });
}

/** Returns visible pane section labels in DOM order. */
const panes = () =>
  screen
    .getAllByRole("region")
    .filter((r) => r.tagName === "SECTION" && r.id.startsWith("pane-"))
    .map((r) => r.getAttribute("aria-label"));

describe("Workspace, playing", () => {
  it("starts with the console alone, and asks for no object until the player builds", async () => {
    localStorage.clear();
    const server = mockServer({ loggedIn: "alice" });
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(/^Connected as/);
    expect(panes()).toEqual(["Console"]);
    expect(screen.queryByRole("tab", { name: "Objects" })).toBeNull();
    expect(screen.queryByRole("tablist", { name: "Panes" })).toBeNull();
    expect(screen.getByRole("button", { name: "Build" }).getAttribute("aria-pressed")).toBe("false");
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Command" }));
    expect(server.log.filter((r) => r.startsWith("GET /api/objects"))).toEqual([]);
  });

  // After the first room output, show the one-time Build hint for players who have not chosen a mode yet.
  it("tells a player new to this browser what Build opens, under the first room, until they choose", async () => {
    localStorage.clear();
    mockServer({ loggedIn: "alice", roomEvents: true });
    render(<App />);
    let log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(/^Connected as/);
    expect(within(log).queryByText(BUILD_HINT)).toBeNull(); // not shown before the first room
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "look{Enter}");
    const room = await within(log).findByRole("region", { name: "The First Room" });
    const hint = within(log).getByText(BUILD_HINT);
    expect(room.compareDocumentPosition(hint) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy(); // appears after the room block
    expect(hint.className).toBe(within(log).getByText(/^Connected as/).className); // styled as a client system notice
    // Shown at most once per page load.
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "look{Enter}");
    await waitFor(() => expect(within(log).getAllByRole("region", { name: "The First Room" })).toHaveLength(2));
    expect(within(log).getAllByText(BUILD_HINT)).toHaveLength(1);

    // Once the player toggles Build, the hint stops appearing on subsequent reloads.
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(panes()).toEqual(["Console"]);
    cleanup();
    render(<App />);
    log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(/^Connected as/);
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "look{Enter}");
    await within(log).findByRole("region", { name: "The First Room" });
    expect(within(log).queryByText(BUILD_HINT)).toBeNull();
  });

  it("shows the panes with Build, and remembers it the next time", async () => {
    await connected("alice", "play");
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
    expect(screen.getByRole("button", { name: "Build" }).getAttribute("aria-pressed")).toBe("true");
    expect(await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` })).toBeDefined();
    expect(localStorage.getItem(MODE_KEY)).toBe("build");

    // Persisted build mode survives reload.
    cleanup();
    render(<App />);
    expect(await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` })).toBeDefined();
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);

    // Toggling back to play mode also persists.
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(panes()).toEqual(["Console"]);
    expect(localStorage.getItem(MODE_KEY)).toBe("play");
    cleanup();
    render(<App />);
    await screen.findByRole("log", { name: "The world" });
    expect(panes()).toEqual(["Console"]);
  });

  it("plays or builds with Ctrl+B, from the command line or the editor, and keeps the editor's draft", async () => {
    const { server } = await connected("merlin", "play");
    const command = screen.getByRole("textbox", { name: "Command" });
    await userEvent.keyboard("{Control>}b{/Control}");
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
    expect(document.activeElement).toBe(command);
    expect(command).toHaveProperty("value", ""); // shortcut does not insert "b" into the command input

    const verbs = await screen.findByRole("region", { name: "Verbs" });
    await userEvent.click(within(verbs).getByRole("button", { name: verbNamed("fumble") }));
    const source = await screen.findByRole("textbox", { name: `Source of #${FIRST_ROOM}.fumble` }, { timeout: 5000 });
    await userEvent.click(source);
    await userEvent.keyboard("# a draft");
    await userEvent.keyboard("{Control>}b{/Control}");
    expect(panes()).toEqual(["Console"]);
    expect(document.activeElement).toBe(command);

    await userEvent.keyboard("{Meta>}b{/Meta}");
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
    expect(screen.getByRole("textbox", { name: `Source of #${FIRST_ROOM}.fumble` }).textContent).toContain("# a draft");
    expect(sent(server, "GET", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(1);
  });

  // Focus the command line with preventScroll so iOS does not pan the page while a tablet keyboard is open.
  it("takes the focus to the command line with no scrolling, for keys typed elsewhere, Build and Play", async () => {
    await connected("alice", "play");
    const command = screen.getByRole("textbox", { name: "Command" });
    const focus = vi.spyOn(command, "focus");
    // Ctrl+B with nothing focused moves focus to the command line without scrolling.
    command.blur();
    await userEvent.keyboard("{Control>}b{/Control}");
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
    expect(document.activeElement).toBe(command);
    expect(focus.mock.calls).toEqual([[{ preventScroll: true }]]);
    // Typing a key or pressing Escape on another control returns focus without scrolling.
    for (const key of ["l", "{Escape}"]) {
      await userEvent.click(await screen.findByRole("button", { name: "Here" }));
      expect(document.activeElement).not.toBe(command);
      focus.mockClear();
      await userEvent.keyboard(key);
      expect(document.activeElement).toBe(command);
      expect(focus.mock.calls).toEqual([[{ preventScroll: true }]]);
    }
    // Switching back to play mode from a soon-hidden pane also uses preventScroll.
    await userEvent.click(screen.getByRole("button", { name: "Here" }));
    focus.mockClear();
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(panes()).toEqual(["Console"]);
    expect(document.activeElement).toBe(command);
    expect(focus.mock.calls).toEqual([[{ preventScroll: true }]]);
  });

  it("builds when an error's link opens the verb it came from", async () => {
    const { log } = await connected("alice", "play");
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "fumble{Enter}");
    await userEvent.click(await within(log).findByRole("button", { name: `Open #${FIRST_ROOM}.fumble at line 4` }));
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
    expect(await screen.findByRole("textbox", { name: `Source of #${FIRST_ROOM}.fumble` })).toBeDefined();
    expect(localStorage.getItem(MODE_KEY)).toBe("build");
  });

  // Help opens the guide in the named guide tab with rel="opener" so the guide omits the "Open Moot" link
  // that would steal this session's WebSocket connection.
  it("links to the guides, in the guides' tab, with this window for its opener", async () => {
    const { banner } = await connected("alice", "play");
    const help = within(banner).getByRole("link", { name: "Help" });
    const open = vi.spyOn(window, "open");
    const link = [help.getAttribute("href"), help.getAttribute("target"), help.getAttribute("rel")];
    expect(link).toEqual([GUIDE, GUIDE_TAB, "opener"]);
    expect(help.getAttribute("title")).toBe("Open the guides in another tab");
    expect(clickPrevented(help)).toBe(false);
    expect(open).not.toHaveBeenCalled();
    // World transcript and connection remain intact.
    expect(screen.getByRole("log", { name: "The world" })).toBeDefined();
    expect(within(banner).getByRole("status").textContent).toBe("Connected");
  });

  it("plays when the browser will not remember", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("refused");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("refused");
    });
    mockServer({ loggedIn: "alice" });
    render(<App />);
    await screen.findByRole("log", { name: "The world" });
    expect(panes()).toEqual(["Console"]);
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
  });
});

describe("Workspace's header, saying how the connection is", () => {
  /** Connects Alice in play mode at `width` and simulates a dropped socket awaiting reconnect. */
  async function waitingToReconnect(width: number) {
    atWidth(width);
    const { server, banner } = await connected("alice", "play");
    const status = within(banner).getByRole("status");
    expect(status.textContent).toBe("Connected");
    const accept = server.accept.bind(server);
    server.accept = (s) => s.drop();
    server.socket.drop(1006);
    return { server, status, accept };
  }

  it("says it shorter on a phone's width, with the whole in its title", async () => {
    const { server, status, accept } = await waitingToReconnect(390);
    await waitFor(() => expect(status.textContent).toBe("Reconnecting in 1s…"));
    expect(status.title).toBe("Disconnected. Trying again in 1s…");
    expect(status.dataset.state).toBe("disconnected");
    server.accept = accept;
    document.dispatchEvent(new Event("visibilitychange")); // returning to the tab reconnects immediately
    await waitFor(() => expect(status.textContent).toBe("Connected"));
    expect(status.title).toBe("Connected");
  });

  it("says it whole on a wide screen", async () => {
    const { status } = await waitingToReconnect(1366);
    await waitFor(() => expect(status.textContent).toBe("Disconnected. Trying again in 1s…"));
    expect(status.title).toBe("Disconnected. Trying again in 1s…");
  });

  it("says when another window has the player, on a phone's width too, until Use here takes them back", async () => {
    atWidth(390);
    const { server, log, banner } = await connected("alice", "play");
    const status = within(banner).getByRole("status");
    server.elsewhere();
    await waitFor(() => expect(status.textContent).toBe("In another window"));
    expect([status.title, status.dataset.state]).toEqual(["In another window", "disconnected"]);
    await userEvent.click(await within(log).findByRole("button", { name: "Use here" }));
    await waitFor(() => expect(status.textContent).toBe("Connected"));
  });

  it("is shortened only for a try that waits, which says in how many seconds", () => {
    expect(shortStatus({ state: "connected", text: "Connected" })).toBe("Connected");
    expect(shortStatus({ state: "connecting", text: "Connecting…" })).toBe("Connecting…");
    expect(shortStatus({ state: "disconnected", text: "Disconnected" })).toBe("Disconnected"); // booted without auto-retry
    expect(shortStatus({ state: "disconnected", text: "Disconnected. Trying again in 16s…", retryIn: 16 })).toBe(
      "Reconnecting in 16s…",
    );
  });

  it("is on one line whatever it says, cut short, and never makes the header wrap", async () => {
    const css = await stylesheet("Workspace.module.css");
    expect(cssRule(css, ".status")).toMatchObject({
      "min-width": "0",
      "white-space": "nowrap",
      overflow: "hidden",
      "text-overflow": "ellipsis",
    });
    // On narrow screens, the header wraps and the status bar reserves 6em flex-basis before growing.
    const narrow = cssMedia(css, "(max-width: 1000px)").inside;
    expect(cssRule(narrow, ".bar")["flex-wrap"]).toBe("wrap");
    expect(cssRule(narrow, ".status").flex).toBe("1 1 6em");
  });
});

describe("Workspace", () => {
  it("shows the player's quota, and no wizard badge for a player who is not one", async () => {
    const { banner } = await connected("alice");
    expect(await within(banner).findByText("0 of 5 objects")).toBeDefined();
    expect(within(banner).getByText("0 of 5 objects").title).toBe("Your quota: 0 of 5 objects, 2 of 3 tasks");
    expect(within(banner).queryByText("wizard")).toBeNull();
  });

  it("shows a wizard's badge, and their objects with no limit", async () => {
    const { banner } = await connected("merlin");
    expect(await within(banner).findByText("11 objects")).toBeDefined(); // includes bundled building commands
    expect(within(banner).getByText("wizard")).toBeDefined();
    expect(within(banner).getByText(`Merlin (#${MERLIN})`)).toBeDefined();
  });

  it("builds by form: makes a chatterbox from the gallery, shows it, says so, and it answers", async () => {
    const { server, log, banner } = await connected("alice");
    expect(paneTab("Objects").getAttribute("aria-selected")).toBe("true");
    const form = await createFrom("Generic Chatterbox", CHATTERBOX);
    await userEvent.type(within(form).getByLabelText("Name"), "Polly");
    await userEvent.click(within(form).getByLabelText("Here, in this room"));
    const replies = within(form).getByLabelText("replies");
    await userEvent.clear(replies);
    await userEvent.paste('{"cracker": "Polly wants one too."}');
    await userEvent.click(within(form).getByRole("button", { name: "Create" }));

    const id = CHATTERBOX + 4; // next ID after pet, social poses, and building commands
    expect(await within(log).findByText(`You made Polly (#${id}), here, in The First Room.`)).toBeDefined();
    expect(await screen.findByRole("article", { name: `Polly (#${id})` })).toBeDefined();
    expect(paneTab("Objects").getAttribute("aria-selected")).toBe("true");
    expect(await within(banner).findByText("1 of 5 objects")).toBeDefined();
    expect(sent(server, "POST", "/api/objects")[0].body).toEqual({
      parent: CHATTERBOX,
      name: "Polly",
      where: "here",
      props: { replies: { cracker: "Polly wants one too." } },
    });

    const command = screen.getByRole("textbox", { name: "Command" });
    await userEvent.type(command, "say a cracker, Polly?{Enter}");
    // Command echo and chatterbox reply belong to the same run, so they share a block.
    const said = 'You say, "a cracker, Polly?"\nPolly says, "Polly wants one too."';
    const block = await within(log).findByText((_, el) => el?.tagName === "P" && el.textContent === said);
    expect(block.className).toMatch(/block/);
  });

  it("makes a room by form nowhere, and says how to reach it, as @create from does", async () => {
    const { server, log } = await connected("alice");
    server.obj(ROOM).fertile = true; // make Generic Room fertile as in the core world
    await searchAndChoose("Generic Room", new RegExp(`^Generic Room #${ROOM}`));
    const prototype = await screen.findByRole("article", { name: `Generic Room (#${ROOM})` });
    await userEvent.click(within(prototype).getByRole("button", { name: "Create from this" }));
    const form = screen.getByRole("form", { name: "New Generic Room" });
    await userEvent.type(within(form).getByLabelText("Name"), "The Far Shore{Enter}");
    const made = await screen.findByRole("article", { name: /^The Far Shore/ });
    const id = Number(/#(\d+)/.exec(made.getAttribute("aria-label")!)![1]);
    expect(
      await within(log).findByText(
        `You made The Far Shore (#${id}), nowhere yet. Connect an exit to it, or go there with @go #${id}.`,
      ),
    ).toBeDefined();
    expect(sent(server, "POST", "/api/objects")[0].body).toEqual({ parent: ROOM, name: "The Far Shore", where: "nowhere" });
  });

  it("says when the player recycles something, and counts it off their quota", async () => {
    const { log, banner } = await connected("alice");
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const form = await createFrom("Generic Pet", PET);
    await userEvent.type(within(form).getByLabelText("Name"), "Tibbles{Enter}");
    const pet = await screen.findByRole("article", { name: /^Tibbles/ });
    expect(await within(banner).findByText("1 of 5 objects")).toBeDefined();
    await userEvent.click(await recycleIn(pet));
    expect(await within(log).findByText(/^You recycled Tibbles \(#\d+\)\.$/)).toBeDefined();
    expect(await within(banner).findByText("0 of 5 objects")).toBeDefined();
    // Navigates back to Alice's inventory where the recycled object was.
    expect(await screen.findByRole("article", { name: `Alice (#${ALICE})` })).toBeDefined();
  });

  it("keeps the header's count as the socket says the quota changed, asking /api/me nothing", async () => {
    startIn("play");
    const server = mockServer({ loggedIn: "alice" });
    server.objectLimit = 100;
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(/^Connected as/);
    const banner = screen.getAllByRole("banner")[0];
    expect(await within(banner).findByText("0 of 100 objects")).toBeDefined();
    const asked = sent(server, "GET", "/api/me").length;

    // Console @create triggers a server quota event without polling /api/me.
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "@create a paper crane{Enter}");
    expect(await within(log).findByText(/^You create a paper crane \(#\d+\)\.$/)).toBeDefined();
    expect(await within(banner).findByText("1 of 100 objects")).toBeDefined();

    // Quota socket events update the header tooltip (including schedules) and data-full state.
    const said = log.textContent;
    server.socket.emit({
      type: "quota",
      quota: { objects: { used: 7, limit: 100 }, tasks: { used: 1, limit: 3 }, schedules: { used: 2, limit: 10 } },
    });
    const count = await within(banner).findByText("7 of 100 objects");
    expect(count.title).toBe("Your quota: 7 of 100 objects, 1 of 3 tasks, 2 of 10 schedules");
    expect(count.dataset.full).toBe("false");
    server.socket.emit({ type: "quota", quota: { objects: { used: 100, limit: 100 }, tasks: { used: 1, limit: 3 } } });
    expect((await within(banner).findByText("100 of 100 objects")).dataset.full).toBe("true");
    // Quota updates neither append transcript lines nor refetch /api/me.
    expect(log.textContent).toBe(said);
    expect(sent(server, "GET", "/api/me")).toHaveLength(asked);
  });

  it("re-fetches the object the objects pane shows when a task of the player's changes it, Refresh still working", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "alice", roomEvents: true, changedEvents: true });
    render(<App />);
    await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    const fetches = () => sent(server, "GET", `/api/objects/${FIRST_ROOM}`).length;

    // An eval command that modifies the room emits a `changed` event, refreshing the object view.
    const before = fetches();
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), ";1 + 1{Enter}");
    await waitFor(() => expect(fetches()).toBe(before + 1));

    // `changed` events for unrelated objects do not refetch the room; manual Refresh still works.
    server.socket.emit({ type: "changed", id: 999 });
    const after = fetches();
    const room = await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    await userEvent.click(within(room).getByRole("button", { name: "Refresh The First Room" }));
    await waitFor(() => expect(fetches()).toBe(after + 1));
  });

  it("keeps a half-filled form in the objects pane while the player reads the guide, or looks at the room", async () => {
    await connected("alice");
    const form = await createFrom("Generic Pet", PET);
    await userEvent.type(within(form).getByLabelText("Name"), "Tib");
    await userEvent.click(paneTab("Guide"));
    await userEvent.click(paneTab("Objects"));
    expect(within(form).getByLabelText("Name")).toHaveProperty("value", "Tib");
    // Back from viewing the room returns to the half-filled form.
    await userEvent.click(screen.getByRole("button", { name: "Here" }));
    const room = await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    await userEvent.click(within(room).getByRole("button", { name: "Back" }));
    expect(screen.getByRole("form", { name: "New Generic Pet" })).toBe(form);
    expect(within(form).getByLabelText("Name")).toHaveProperty("value", "Tib");
  });

  it("shows the object a chip names in the objects pane, from the form for a new object too", async () => {
    await connected("alice");
    const form = await createFrom("Generic Pet", PET);
    await userEvent.type(within(form).getByLabelText("home"), `${ROCK}{Enter}`);
    await userEvent.click(await within(form).findByRole("button", { name: `#${ROCK} a grey rock` }));
    const rock = await screen.findByRole("article", { name: `a grey rock (#${ROCK})` });
    expect(paneTab("Objects").getAttribute("aria-selected")).toBe("true");
    expect(screen.queryByRole("form", { name: "New Generic Pet" })).toBeNull();
    await userEvent.click(within(rock).getByRole("button", { name: "Back" }));
    expect(within(form).getByRole("button", { name: `#${ROCK} a grey rock` })).toBeDefined();
  });

  it("edits text of several lines in the editor pane, as plain text, and keeps its draft in its tab", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ALICE).props.story = { value: "Once.\nTwice.", owner: ALICE, perms: "rw", defines: true };
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    const alice = await screen.findByRole("article", { name: `Alice (#${ALICE})` });
    await userEvent.click(within(alice).getByRole("button", { name: "Edit story" }));

    const view = await codeView(`Text of #${ALICE}.story`);
    expect(view.state.doc.toString()).toBe("Once.\nTwice.");
    expect(view.dom.querySelector(".cm-lineNumbers")).toBeNull(); // plain text omits line numbers
    expect(screen.getByRole("heading", { name: `#${ALICE}.story` })).toBeDefined();
    expect(editorTab("Editor").getAttribute("aria-selected")).toBe("true"); // pane tab remains "Editor" regardless of item type
    await waitFor(() => expect(view.hasFocus).toBe(true));

    setCode(view, "Once.\nTwice.\nThrice.");
    await waitFor(() => expect(editorTab("Editor ●")).toBeDefined());
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    expect(await screen.findByText("Saved.")).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${ALICE}/props/story`).map((r) => r.body)).toEqual([
      { value: "Once.\nTwice.\nThrice." },
    ]);
    await waitFor(() => expect(within(alice).getByText("3 lines")).toBeDefined()); // object view refreshes with new line count

    setCode(view, "Once upon a time.");
    await waitFor(() => expect(editorTab("Editor ●")).toBeDefined());
    // Opening a verb opens a new tab without discarding the unsaved text draft.
    const verbs = within(alice).getByRole("region", { name: "Verbs" });
    await userEvent.click(within(verbs).getByRole("button", { name: verbNamed("inventory") }));
    expect(await codeView(`Source of #${PLAYER}.inventory`)).toBeDefined();
    expect(confirm).not.toHaveBeenCalled();
    expect(editorTab("Editor ●").getAttribute("aria-selected")).toBe("true");
    const open = screen.getByRole("tablist", { name: "Open in the editor" });
    expect(within(open).getAllByRole("tab").map((t) => t.textContent)).toEqual([
      `#${ALICE}.story ●`,
      `#${PLAYER}.inventory`,
    ]);
    await userEvent.click(within(open).getByRole("tab", { name: `#${ALICE}.story ●` }));
    expect((await codeView(`Text of #${ALICE}.story`)).state.doc.toString()).toBe("Once upon a time.");
    expect(editorTab("Editor ●").getAttribute("aria-selected")).toBe("true");
  });

  it("opens a short text, or a dict as JSON, in the editor pane from its property's link", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ALICE).props.motto = { value: "Carpe diem.", owner: ALICE, perms: "rw", defines: true };
    server.obj(ALICE).props.scores = { value: { chess: 3 }, owner: ALICE, perms: "rw", defines: true };
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    const alice = await screen.findByRole("article", { name: `Alice (#${ALICE})` });
    await userEvent.click(within(alice).getByRole("button", { name: "Open motto in the editor" }));
    expect((await codeView(`Text of #${ALICE}.motto`)).state.doc.toString()).toBe("Carpe diem.");
    await userEvent.click(within(alice).getByRole("button", { name: "Open scores in the editor" }));
    const view = await codeView(`JSON of #${ALICE}.scores`);
    expect(view.state.doc.toString()).toBe('{\n  "chess": 3\n}');
    setCode(view, '{"chess": 5}');
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    expect(await screen.findByText("Saved.")).toBeDefined();
    const scores = () => within(alice).getByRole("row", { name: /^scores/ });
    await waitFor(() => expect(within(scores()).getByRole("definition").textContent).toBe("5")); // object view refreshes with saved JSON value
    expect(sent(server, "PUT", `/api/objects/${ALICE}/props/scores`).map((r) => r.body)).toEqual([
      { value: { chess: 5 } },
    ]);
  });

  it("opens a declared field in the editor pane from its form, which then shows what was saved there", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "alice" });
    const pet = make(server, { parent: PET, name: "Tibbles", where: "here" });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: `#${pet.id} Tibbles` }));
    const article = await screen.findByRole("article", { name: `Tibbles (#${pet.id})` });
    const form = within(article).getByRole("form", { name: "Settings of Tibbles" });
    const field = (name: string) => within(form).getByLabelText(name) as HTMLTextAreaElement;
    // Locally edited settings fields stay intact while other fields update after saving in the editor.
    await userEvent.clear(field("sound"));
    await userEvent.type(field("sound"), "mews");

    await userEvent.click(within(form).getByRole("button", { name: "Open story in the editor" }));
    const story = await codeView(`Text of #${pet.id}.story`);
    expect(story.state.doc.toString()).toBe("");
    await waitFor(() => expect(story.hasFocus).toBe(true));
    setCode(story, "Found in a barn.\nFed ever since.");
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    expect(await screen.findByText("Saved.")).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${pet.id}/props/story`).map((r) => r.body)).toEqual([
      { value: "Found in a barn.\nFed ever since." },
    ]);
    await waitFor(() => expect(field("story").value).toBe("Found in a barn.\nFed ever since.")); // settings form reflects saved story
    expect(field("sound").value).toBe("mews");
    expect(within(form).getByRole("button", { name: "Save settings" })).toHaveProperty("disabled", false); // Save settings remains enabled for unsaved `sound` edit

    // Lists open in JSON mode.
    await userEvent.click(within(form).getByRole("button", { name: "Open tricks in the editor" }));
    const tricks = await codeView(`JSON of #${pet.id}.tricks`);
    expect(tricks.state.doc.toString()).toBe('[\n  "sit"\n]');
    await waitFor(() => expect(tricks.hasFocus).toBe(true));
    setCode(tricks, '["sit", "beg"]');
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(field("tricks").value).toBe('["sit","beg"]'));
    expect(sent(server, "PUT", `/api/objects/${pet.id}/props/tricks`).map((r) => r.body)).toEqual([
      { value: ["sit", "beg"] },
    ]);

    // New-object creation forms omit "Open in editor" buttons since the object does not exist yet.
    await userEvent.click(within(article).getByRole("button", { name: "Create from this" }));
    const making = screen.getByRole("form", { name: "New Tibbles" });
    expect(within(making).getByLabelText("story")).toBeDefined();
    expect(within(making).queryAllByRole("button", { name: /in the editor$/ })).toEqual([]);
  });

  it("lists the tasks in a tab beside the editor, and kills one", async () => {
    const { server } = await connected("alice");
    expect(sent(server, "GET", "/api/tasks")).toHaveLength(0); // tasks are fetched lazily when the Tasks tab opens
    await userEvent.click(screen.getByRole("tab", { name: "Tasks" }));
    const tasks = screen.getByRole("tabpanel", { name: "Tasks" });
    expect(await within(tasks).findByText("2 of 3 tasks")).toBeDefined();
    expect(within(tasks).queryByRole("combobox", { name: "Owner" })).toBeNull(); // non-wizards see only their own tasks
    await userEvent.click(within(tasks).getByRole("button", { name: "Kill task 24" }));
    const asked = await screen.findByRole("alertdialog", { name: `Kill #${ALICE}.nap?` });
    await userEvent.click(within(asked).getByRole("button", { name: "Kill" }));
    expect(await within(tasks).findByText("1 of 3 tasks")).toBeDefined();
    expect(sent(server, "DELETE", "/api/tasks/24")).toHaveLength(1);

    // Opening a verb switches back to the Editor tab.
    await userEvent.click(paneTab("Objects"));
    const verbs = screen.getByRole("region", { name: "Verbs" });
    await userEvent.click(within(verbs).getByRole("button", { name: verbNamed("look") }));
    await waitFor(() =>
      expect(editorTab("Editor").getAttribute("aria-selected")).toBe("true"),
    );
    const panel = screen.getByRole("tab", { name: "Tasks" }).getAttribute("aria-controls")!;
    expect(document.getElementById(panel)?.hidden).toBe(true); // hidden panel is excluded from accessible queries
  });
});

// Legacy servers that report changed terms without gating commands display a non-blocking terms banner.
describe("Workspace, when the terms have changed, on a server that does not wait for them", () => {
  it("says so over the console, links to them, and Accept accepts them", async () => {
    startIn("play");
    const server = mockServer({ loggedIn: "alice" });
    server.termsGate = false;
    server.terms = "Be kind.";
    server.acceptTerms(server.accounts[1]);
    server.terms = "Be kind, and tidy.";
    render(<App />);
    const banner = await screen.findByRole("region", { name: "The terms" });
    expect(banner.textContent).toMatch(/^The terms have changed\. Read them/);
    // Link opens in the named guide tab with rel="opener" so the guide omits "Open Moot".
    const link = within(banner).getByRole("link", { name: "Read them" });
    const open = vi.spyOn(window, "open");
    const attributes = [link.getAttribute("href"), link.getAttribute("target"), link.getAttribute("rel")];
    expect(attributes).toEqual([TERMS_PATH, GUIDE_TAB, "opener"]);
    expect(clickPrevented(link)).toBe(false);
    expect(open).not.toHaveBeenCalled();
    // Rendered above the console pane.
    const console = document.getElementById("pane-console")!;
    expect(banner.compareDocumentPosition(console) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    await userEvent.click(within(banner).getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(screen.queryByRole("region", { name: "The terms" })).toBeNull());
    expect(sent(server, "POST", "/api/account/accept").map((r) => r.body)).toEqual([{}]);
    expect(server.accounts[1].accepted?.hash).toBe(server.termsHash());
  });

  it("says why the terms were not accepted", async () => {
    startIn("play");
    const server = mockServer({ loggedIn: "alice" });
    server.termsGate = false;
    server.terms = "Be kind.";
    withoutRoutes(server, /^\/api\/account\/accept$/);
    render(<App />);
    const banner = await screen.findByRole("region", { name: "The terms" });
    await userEvent.click(within(banner).getByRole("button", { name: "Accept" }));
    expect((await within(banner).findByRole("alert")).textContent).toBe("Not accepted: That did not work. The server answered 404.");
  });

  it("says nothing while the player has accepted the terms as they are, or there are none", async () => {
    const { server } = await connected("alice", "play");
    expect(screen.queryByRole("region", { name: "The terms" })).toBeNull();
    expect(sent(server, "GET", "/api/me").length).toBeGreaterThan(0);
  });
});

describe("Workspace, for a wizard", () => {
  it("counts the reports that wait, on Build while playing, and on the Admin tab", async () => {
    startIn("play");
    const server = mockServer({ loggedIn: "merlin" });
    server.report(ALICE, "Someone is shouting.");
    server.report(ALICE, "The gate squeaks.");
    render(<App />);
    const build = await screen.findByRole("button", { name: "Build", description: "2 reports wait" });
    await userEvent.click(build);
    expect(screen.getByRole("button", { name: "Build" }).getAttribute("aria-describedby")).toBeNull();
    const tab = await screen.findByRole("tab", { name: "Admin", description: "2 reports wait" });
    await userEvent.click(tab);
    const panel = screen.getByRole("tabpanel", { name: "Admin" });
    const waiting = await within(panel).findByRole("list", { name: "Reports waiting" });
    // Clicking Resolve opens an optional note field; clicking Resolve inside confirms it.
    const [first] = within(waiting).getAllByRole("listitem");
    await userEvent.click(within(first).getByRole("button", { name: "Resolve" }));
    await userEvent.click(within(first).getByRole("button", { name: "Resolve" }));
    expect(await screen.findByRole("tab", { name: "Admin", description: "1 report waits" })).toBeDefined();
    await userEvent.click(within(waiting).getByRole("button", { name: "Resolve" }));
    await userEvent.click(within(waiting).getByRole("button", { name: "Resolve" }));
    await waitFor(() =>
      expect(screen.getByRole("tab", { name: "Admin" }).getAttribute("aria-describedby")).toBeNull(),
    );
    expect(screen.getByRole("tab", { name: "Admin" }).textContent).toBe("Admin");
  });

  it("lists a report made while the wizard is connected, and counts it, with no reconnect", async () => {
    const { server } = await connected("merlin");
    await userEvent.click(await screen.findByRole("tab", { name: "Admin" }));
    const panel = screen.getByRole("tabpanel", { name: "Admin" });
    expect(await within(panel).findByText("No report waits.")).toBeDefined();
    const sockets = server.sockets.length;
    act(() => void server.report(ALICE, "Bob keeps shouting.")); // Server pushes a live report event over the socket.
    const waiting = await within(panel).findByRole("list", { name: "Reports waiting" });
    expect(within(waiting).getByText("Bob keeps shouting.")).toBeDefined();
    expect(await screen.findByRole("tab", { name: "Admin", description: "1 report waits" })).toBeDefined();
    expect(server.sockets).toHaveLength(sockets);
    // When resolved elsewhere (for example, by another admin), the server sends open: 0.
    act(() => server.socket.emit({ type: "reports", open: 0 }));
    await waitFor(() => expect(screen.getByRole("tab", { name: "Admin" }).getAttribute("aria-describedby")).toBeNull());
  });

  it("names each pane's Refresh for what it refreshes, so that no two are alike", async () => {
    await connected("merlin");
    await userEvent.click(await screen.findByRole("tab", { name: "Admin" }));
    await screen.findByRole("button", { name: "Refresh the Admin pane" });
    const names = screen
      .getAllByRole("button", { name: /^Refresh/, hidden: true })
      .map((b) => b.getAttribute("aria-label"));
    expect(names.sort()).toEqual(["Refresh tasks", "Refresh the Admin pane", "Refresh The First Room"].sort());
    // Each button uses the refresh icon with a descriptive tooltip.
    for (const name of names) {
      const button = screen.getByRole("button", { name: name!, hidden: true });
      expect([button.querySelector("svg")?.dataset.icon, button.textContent]).toEqual(["refresh", ""]);
      expect(button.title).not.toBe("");
    }
  });

  it("shows a wizard everyone's tasks in the Tasks pane, and what each player connected uses", async () => {
    const { server } = await connected("merlin");
    server.statuses.set(ALICE, "online");
    await userEvent.click(screen.getByRole("tab", { name: "Tasks" }));
    const tasks = screen.getByRole("tabpanel", { name: "Tasks" });
    expect(await within(tasks).findByText("You see every player's tasks and can stop any of them.")).toBeDefined();
    expect((await within(tasks).findByRole("listitem", { name: "Task 24" })).textContent).toContain("owned by Alice");
    const usage = await within(tasks).findByRole("table", { name: "Usage of each player connected" });
    expect(within(usage).getByRole("rowheader", { name: new RegExp(`Alice \\(#${ALICE}\\)$`) })).toBeDefined();
  });

  it("has an Admin tab beside the tasks, whose chips show a player's object", async () => {
    const { server } = await connected("merlin");
    await userEvent.click(await screen.findByRole("tab", { name: "Admin" }));
    const panel = screen.getByRole("tabpanel", { name: "Admin" });
    const alice = await within(panel).findByRole("button", { name: `#${ALICE} Alice` });
    expect(sent(server, "GET", "/api/admin/players").length).toBeGreaterThan(0);
    await userEvent.click(alice);
    expect(await screen.findByRole("article", { name: `Alice (#${ALICE})` })).toBeDefined();
    expect(columnTab("Objects").getAttribute("aria-selected")).toBe("true");
  });

  it("asks only once building", async () => {
    const { server } = await connected("merlin", "play");
    expect(server.log.filter((r) => r.includes("/api/admin/"))).toEqual([]);
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(await screen.findByRole("tab", { name: "Admin" })).toBeDefined();
  });

  it("has an Admin tab for a player with the admin grant, who may not give wizard or admin", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "alice" });
    server.grant(ALICE, "programmer", "admin");
    render(<App />);
    const banner = (await screen.findAllByRole("banner"))[0];
    expect(await within(banner).findByText("admin")).toBeDefined();
    await userEvent.click(await screen.findByRole("tab", { name: "Admin" }));
    const panel = screen.getByRole("tabpanel", { name: "Admin" });
    const merlin = await within(panel).findByRole("cell", { name: "Grants of merlin" });
    expect(within(merlin).getByRole("checkbox", { name: "wizard" })).toHaveProperty("disabled", true);
    expect(within(merlin).getByRole("checkbox", { name: "programmer" })).toHaveProperty("disabled", false);
    // Non-wizard admins remain subject to object quotas.
    expect(within(banner).getByText("0 of 5 objects")).toBeDefined();
  });

  it("has no Admin tab for a player who is not a wizard, and asks nothing", async () => {
    const { server } = await connected("alice");
    await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    expect(screen.getByRole("tablist", { name: "Editor pane" }).textContent).toBe("EditorTasks");
    expect(server.log.filter((r) => r.includes("/api/admin/"))).toEqual([]);
  });

  it("has no Admin tab when the server has no such route", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "merlin" });
    withoutRoutes(server, /^\/api\/admin\//);
    render(<App />);
    await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    await waitFor(() => expect(sent(server, "GET", "/api/admin/settings").length).toBeGreaterThan(0));
    await new Promise((done) => setTimeout(done, 20));
    expect(screen.queryByRole("tab", { name: "Admin" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

// Editor tabs: one tab per open verb or text property, preserving drafts across tab switches
// and persisting open tabs (not drafts) in localStorage.
describe("Workspace, the editor's tabs", () => {
  /** Render the app in Build mode as `who` and wait for the starting room to load. */
  async function building(who: "alice" | "merlin" = "merlin", pointer: "fine" | "coarse" = "fine") {
    atWidth(1440, pointer);
    startIn("build");
    const server = mockServer({ loggedIn: who });
    render(<App />);
    await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    return server;
  }

  /** Click `verb` in the Verbs list of the displayed object `name`. */
  async function openVerb(verb: string, name = `The First Room (#${FIRST_ROOM})`) {
    const article = await screen.findByRole("article", { name });
    await userEvent.click(within(within(article).getByRole("region", { name: "Verbs" })).getByRole("button", { name: verbNamed(verb) }));
  }

  const row = () => screen.getByRole("tablist", { name: "Open in the editor" });
  /** Open tab labels and the active tab label. */
  const tabs = () => within(row()).getAllByRole("tab").map((t) => t.textContent);
  const shown = () => within(row()).getByRole("tab", { selected: true }).textContent;
  const fumble = `#${FIRST_ROOM}.fumble`;
  const look = `#${ROOM}.look`;
  const inventory = `#${PLAYER}.inventory`;

  it("opens each verb in a tab of its own, after the one shown, and one open already in its tab", async () => {
    const server = await building();
    expect(screen.queryByRole("tablist", { name: "Open in the editor" })).toBeNull();
    await openVerb("fumble");
    await codeView(`Source of ${fumble}`);
    expect([tabs(), shown()]).toEqual([[fumble], fumble]);
    await openVerb("look");
    await codeView(`Source of ${look}`);
    expect([tabs(), shown()]).toEqual([[fumble, look], look]);
    expect(screen.queryByRole("textbox", { name: `Source of ${fumble}` })).toBeNull(); // Hidden while keeping its editor mounted.
    // Reopening an already-open verb selects its existing tab without refetching.
    await userEvent.click(within(row()).getByRole("tab", { name: fumble }));
    await openVerb("look");
    expect([tabs(), shown()]).toEqual([[fumble, look], look]);
    expect(sent(server, "GET", `/api/objects/${ROOM}/verbs/look`)).toHaveLength(1);
    // New tabs open immediately after the active tab.
    await userEvent.click(within(row()).getByRole("tab", { name: fumble }));
    await searchAndChoose("Merlin", `Merlin #${MERLIN}`);
    await openVerb("inventory", `Merlin (#${MERLIN})`);
    await codeView(`Source of ${inventory}`);
    expect([tabs(), shown()]).toEqual([[fumble, inventory, look], inventory]);
    // Only the active tab's editor panel is visible.
    const panel = document.getElementById(within(row()).getByRole("tab", { name: inventory }).getAttribute("aria-controls")!);
    expect(panel?.hidden).toBe(false);
    expect([...document.querySelectorAll("[id^=editor-panel-]")].filter((p) => !(p as HTMLElement).hidden)).toEqual([panel]);
  });

  it("names each tab's commands field by its own label and its verb, the tab shown and those hidden", async () => {
    await building();
    await openVerb("fumble");
    await codeView(`Source of ${fumble}`);
    await openVerb("look");
    await codeView(`Source of ${look}`);
    // Each tab uses unique IDs and verb-specific labels so hidden and visible Commands fields never collide.
    const label = (verb: string) => `Commands of ${verb} (one pattern per line, such as look at <thing>)`;
    expect(screen.getByRole("textbox", { name: label(look) })).toHaveProperty("value", "l*ook\nl*ook [at|in|on] <thing>");
    expect(screen.getAllByRole("textbox", { name: /^Commands of /, hidden: true })).toHaveLength(2);
    expect(screen.getAllByRole("textbox", { name: label(fumble), hidden: true })).toHaveLength(1);
    await userEvent.click(within(row()).getByRole("tab", { name: fumble }));
    expect(screen.getByRole("textbox", { name: label(fumble) })).toHaveProperty("value", "fumble");
  });

  it("keeps each tab's draft while another is shown, and marks those with unsaved changes", async () => {
    const server = await building();
    await openVerb("fumble");
    setCode(await codeView(`Source of ${fumble}`), "def fumble():\n    pass  # one\n");
    await openVerb("look");
    const second = await codeView(`Source of ${look}`);
    expect(tabs()).toEqual([`${fumble} ●`, look]);
    expect(editorTab("Editor ●")).toBeDefined(); // Pane tab shows the dirty indicator while any tab is dirty.
    setCode(second, "def look():\n    pass  # two\n");
    await userEvent.click(within(row()).getByRole("tab", { name: `${fumble} ●` }));
    expect((await codeView(`Source of ${fumble}`)).state.doc.toString()).toContain("# one");
    await userEvent.click(within(row()).getByRole("tab", { name: `${look} ●` }));
    expect((await codeView(`Source of ${look}`)).state.doc.toString()).toContain("# two");
    // Saving clears the dirty dot for that tab only and refetches its history.
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(tabs()).toEqual([`${fumble} ●`, look]));
    expect(sent(server, "GET", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(1);
    expect(sent(server, "GET", `/api/objects/${ROOM}/verbs/look`)).toHaveLength(2);
  });

  it("closes a tab with its ×, asking first of unsaved changes, and shows the next; the last leaves the pane empty", async () => {
    await building();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    await openVerb("fumble");
    await codeView(`Source of ${fumble}`);
    await openVerb("look");
    setCode(await codeView(`Source of ${look}`), "def look():\n    pass  # changed\n");
    await userEvent.click(within(row()).getByRole("tab", { name: fumble }));
    await openVerb("look"); // Re-selecting preserves the draft.
    await userEvent.click(within(row()).getByRole("button", { name: `Close ${look}` }));
    expect(confirm).toHaveBeenCalledWith(`${look} has unsaved changes. Close it and discard them?`);
    expect(tabs()).toEqual([fumble, `${look} ●`]);
    confirm.mockReturnValue(true);
    await userEvent.click(within(row()).getByRole("button", { name: `Close ${look}` }));
    expect([tabs(), shown()]).toEqual([[fumble], fumble]); // Closing the last tab selects the preceding tab.
    expect(await codeView(`Source of ${fumble}`)).toBeDefined();
    // Clean tabs close without confirmation via either the editor's Close button or the tab's close icon.
    confirm.mockClear();
    await openVerb("look");
    await codeView(`Source of ${look}`);
    await userEvent.click(within(document.getElementById("panel-verb")!).getByRole("button", { name: "Close" }));
    expect([tabs(), shown()]).toEqual([[fumble], fumble]);
    await userEvent.click(within(row()).getByRole("button", { name: `Close ${fumble}` }));
    expect(confirm).not.toHaveBeenCalled();
    expect(screen.queryByRole("tablist", { name: "Open in the editor" })).toBeNull();
    expect(within(document.getElementById("panel-verb")!).getByText(NOTHING_OPEN)).toBeDefined();
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Command" }));
  });

  it("shows the next tab and the one before with Ctrl+Shift+] and [, and closes the one shown with Ctrl+W", async () => {
    await building();
    await openVerb("fumble");
    await codeView(`Source of ${fumble}`);
    await openVerb("look");
    const lookView = await codeView(`Source of ${look}`);
    await userEvent.click(within(row()).getByRole("tab", { name: fumble }));
    const fumbleView = await codeView(`Source of ${fumble}`);
    fumbleView.focus();
    await userEvent.keyboard("{Control>}{Shift>}]{/Shift}{/Control}");
    expect(shown()).toBe(look);
    expect(lookView.hasFocus).toBe(true);
    await userEvent.keyboard("{Control>}{Shift>}]{/Shift}{/Control}"); // Wraps around to the first tab.
    expect(shown()).toBe(fumble);
    expect(fumbleView.hasFocus).toBe(true);
    await userEvent.keyboard("{Control>}{Shift>}[[{/Shift}{/Control}"); // Wraps backward to the last tab.
    expect(shown()).toBe(look);
    expect(lookView.state.doc.toString()).not.toContain("]"); // Shortcut does not insert or indent text.
    // Shortcuts only apply when focus is inside the editor, not the command line.
    const command = screen.getByRole("textbox", { name: "Command" });
    command.focus();
    await userEvent.keyboard("{Control>}w{/Control}");
    expect(tabs()).toEqual([fumble, look]);
    lookView.focus();
    await userEvent.keyboard("{Control>}w{/Control}");
    expect([tabs(), shown()]).toEqual([[fumble], fumble]);
    expect(fumbleView.hasFocus).toBe(true);
    await userEvent.keyboard("{Control>}w{/Control}");
    expect(screen.queryByRole("tablist", { name: "Open in the editor" })).toBeNull();
    expect(document.activeElement).toBe(command);
  });

  it("is remembered: what each tab has open, and the one shown, each opened afresh the next time", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ALICE).props.story = { value: "Once.\nTwice.", owner: ALICE, perms: "rw", defines: true };
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    const alice = await screen.findByRole("article", { name: `Alice (#${ALICE})` });
    await userEvent.click(within(alice).getByRole("button", { name: "Edit story" }));
    setCode(await codeView(`Text of #${ALICE}.story`), "Once upon a time."); // Unsaved drafts are not persisted.
    await openVerb("inventory", `Alice (#${ALICE})`);
    await codeView(`Source of ${inventory}`);
    await userEvent.click(within(row()).getByRole("tab", { name: `#${ALICE}.story ●` }));
    // Inherited verb opened from Alice's view preserves the `on` target for her schedule.
    expect(JSON.parse(localStorage.getItem(EDITOR_KEY)!)).toEqual({
      open: [
        { object: ALICE, prop: "story" },
        { object: PLAYER, verb: "inventory", on: ALICE },
      ],
      active: 0,
    });

    // Next session restores the tab list and active index, fetching fresh content without drafts.
    cleanup();
    localStorage.setItem(MODE_KEY, "build");
    render(<App />);
    expect((await codeView(`Text of #${ALICE}.story`)).state.doc.toString()).toBe("Once.\nTwice.");
    expect([tabs(), shown()]).toEqual([[`#${ALICE}.story`, inventory], `#${ALICE}.story`]);
    expect(editorTab("Editor").getAttribute("aria-selected")).toBe("true");
    await userEvent.click(within(row()).getByRole("tab", { name: inventory }));
    expect(await codeView(`Source of ${inventory}`)).toBeDefined();
    expect(await screen.findByRole("region", { name: `Schedule on #${ALICE}` })).toBeDefined();
    expect(sent(server, "GET", `/api/objects/${PLAYER}/verbs/inventory`)).toHaveLength(2);
    expect(sent(server, "GET", `/api/objects/${ALICE}/props/story`)).toHaveLength(2);
  });

  it("closes a remembered tab whose verb or property is no longer there, and the console says so", async () => {
    localStorage.setItem(
      EDITOR_KEY,
      JSON.stringify({
        open: [
          { object: FIRST_ROOM, verb: "vanished" },
          { object: FIRST_ROOM, verb: "fumble" },
          { object: ALICE, prop: "gone", json: true },
          { object: "#6", verb: "fumble" }, // Malformed entry is ignored.
        ],
        active: 1,
      }),
    );
    const server = await building("alice");
    const log = screen.getByRole("log", { name: "The world" });
    expect(await within(log).findByText(`#${FIRST_ROOM}.vanished is no longer there, so its tab is closed.`)).toBeDefined();
    expect(await within(log).findByText(`#${ALICE}.gone is no longer there, so its tab is closed.`)).toBeDefined();
    expect([tabs(), shown()]).toEqual([[fumble], fumble]);
    expect(await codeView(`Source of ${fumble}`)).toBeDefined();
    await waitFor(() =>
      expect(JSON.parse(localStorage.getItem(EDITOR_KEY)!)).toEqual({
        open: [{ object: FIRST_ROOM, verb: "fumble" }],
        active: 0,
      }),
    );
    expect(sent(server, "GET", `/api/objects/${FIRST_ROOM}/verbs/vanished`)).toHaveLength(1);
  });

  it("remembers a new verb only once it is saved, so that one never saved does not open again", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "alice" });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    const alice = await screen.findByRole("article", { name: `Alice (#${ALICE})` });
    const add = async (name: string) => {
      await userEvent.click(within(alice).getByRole("button", { name: "Add verb" }));
      await userEvent.type(within(alice).getByLabelText("Verb name"), `${name}{Enter}`);
      return codeView(`Source of #${ALICE}.${name}`);
    };
    await add("wave");
    expect(tabs()).toEqual([`#${ALICE}.wave ●`]);
    expect(localStorage.getItem(EDITOR_KEY)).toBeNull(); // Unsaved new verbs are not persisted.
    await add("bow");
    await userEvent.keyboard("{Control>}{Enter}{/Control}"); // Save bow; leave wave unsaved.
    await waitFor(() =>
      expect(JSON.parse(localStorage.getItem(EDITOR_KEY)!)).toEqual({ open: [{ object: ALICE, verb: "bow" }], active: 0 }),
    );
    // Next session restores only the saved verb, without warning about the unsaved one.
    cleanup();
    localStorage.setItem(MODE_KEY, "build");
    render(<App />);
    expect(await codeView(`Source of #${ALICE}.bow`)).toBeDefined();
    expect(tabs()).toEqual([`#${ALICE}.bow`]);
    expect(sent(server, "GET", `/api/objects/${ALICE}/verbs/wave`)).toEqual([]);
    expect(screen.getByRole("log", { name: "The world" }).textContent).not.toMatch(/no longer there/);
  });

  it("makes the tabs' editors only once the pane is shown: playing, nothing remembered is loaded", async () => {
    localStorage.setItem(EDITOR_KEY, JSON.stringify({ open: [{ object: FIRST_ROOM, verb: "fumble" }], active: 0 }));
    startIn("play");
    const server = mockServer({ loggedIn: "merlin" });
    render(<App />);
    await within(await screen.findByRole("log", { name: "The world" })).findByText(/^Connected as/);
    expect(sent(server, "GET", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(0);
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(await codeView(`Source of ${fumble}`)).toBeDefined();
    expect(sent(server, "GET", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(1);
  });

  it("asks of every tab's unsaved changes as the player logs out", async () => {
    await building();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    await openVerb("fumble");
    setCode(await codeView(`Source of ${fumble}`), "def fumble():\n    pass  # one\n");
    await openVerb("look");
    setCode(await codeView(`Source of ${look}`), "def look():\n    pass  # two\n");
    await logOut();
    expect(confirm).toHaveBeenCalledWith("2 tabs in the editor have unsaved changes. Log out and discard them?");
    expect(tabs()).toEqual([`${fumble} ●`, `${look} ●`]);
  });

  it("opens a verb overridden in the Objects pane in a new tab, the player's to change", async () => {
    const server = await building("alice");
    await openVerb("fumble");
    await codeView(`Source of ${fumble}`);
    await userEvent.click(screen.getByRole("button", { name: `#${ALICE} Alice` }));
    const alice = await screen.findByRole("article", { name: `Alice (#${ALICE})` });
    const verbs = within(alice).getByRole("region", { name: "Verbs" });
    await userEvent.click((await rowAction(verbs, `#${PLAYER}.inventory on Alice`, `Override #${PLAYER}.inventory`))!);
    const view = await codeView(`Source of #${ALICE}.inventory`);
    expect([tabs(), shown()]).toEqual([[fumble, `#${ALICE}.inventory`], `#${ALICE}.inventory`]);
    expect(view.state.readOnly).toBe(false); // Writable by Alice.
    // Server-generated override delegates to the inherited verb.
    expect(view.state.doc.toString()).toBe(server.obj(ALICE).verbs.inventory.source);
    expect(view.state.doc.toString()).toMatch(/^def inventory\(\):\n(.*\n)* {4}return inherited\(\)\n$/);
    expect(server.obj(PLAYER).verbs.inventory.source).not.toMatch(/inherited/);
  });

  it("keeps one tab for a verb opened from two things that inherit it, its schedule that of the last", async () => {
    // Opening an inherited verb from different child objects reuses its defining tab and updates the schedule target.
    // Opening it from the prototype clears the child target.
    startIn("build");
    atWidth(1440);
    const server = mockServer({ loggedIn: "alice" });
    const red = make(server, { parent: CHATTERBOX, name: "a red parrot", where: "inventory" }).id;
    const blue = make(server, { parent: CHATTERBOX, name: "a blue parrot", where: "inventory" }).id;
    render(<App />);
    await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    const hear = `#${CHATTERBOX}.hear`;
    const schedule = (name: string) => screen.findByRole("region", { name });
    await searchAndChoose("red parrot", `a red parrot #${red}`);
    await openVerb("hear", `a red parrot (#${red})`);
    await codeView(`Source of ${hear}`);
    expect(await within(await schedule(`Schedule on #${red}`)).findByText("Not scheduled.")).toBeDefined();
    await searchAndChoose("blue parrot", `a blue parrot #${blue}`);
    await openVerb("hear", `a blue parrot (#${blue})`);
    expect(await within(await schedule(`Schedule on #${blue}`)).findByText("Not scheduled.")).toBeDefined();
    expect([tabs(), shown()]).toEqual([[hear], hear]);
    expect(screen.queryByRole("region", { name: `Schedule on #${red}` })).toBeNull();
    expect(sent(server, "GET", `/api/objects/${CHATTERBOX}/verbs/hear`)).toHaveLength(1); // Verb source fetched once.
    await searchAndChoose("Generic Chatterbox", `Generic Chatterbox #${CHATTERBOX}`);
    await openVerb("hear", `Generic Chatterbox (#${CHATTERBOX})`);
    await waitFor(() => expect(screen.queryByRole("region", { name: `Schedule on #${blue}` })).toBeNull());
    expect([tabs(), shown()]).toEqual([[hear], hear]);
    expect(screen.queryByRole("region", { name: /^Schedule/ })).toBeNull();
    expect(sent(server, "GET", `/api/objects/${CHATTERBOX}/verbs/hear/schedule`)).toHaveLength(0);
  });

  it("opens a schedule from the Tasks pane in its verb's one tab, with the schedule of the thing it is on", async () => {
    // Opening a scheduled inherited verb from the Tasks pane opens its defining verb tab with the scheduled object's schedule.
    startIn("build");
    atWidth(1440);
    const server = mockServer({ loggedIn: "alice" });
    const red = make(server, { parent: CHATTERBOX, name: "a red parrot", where: "inventory" }).id;
    const id = `schedule-${red}-hear`;
    server.tasks.push({
      id,
      kind: "schedule",
      object: red,
      verb: "hear",
      owner: ALICE,
      at: Date.now() + 90_000,
      enabled: false,
      failures: 3,
      every: 90,
    });
    render(<App />);
    await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    const hear = `#${CHATTERBOX}.hear`;
    await userEvent.click(editorTab("Tasks"));
    const tasks = screen.getByRole("tabpanel", { name: "Tasks" });
    const row = await within(tasks).findByRole("listitem", { name: `Task ${id}` });
    await userEvent.click(within(row).getByRole("button", { name: `#${red}.hear` }));
    await codeView(`Source of ${hear}`);
    expect(editorTab("Editor").getAttribute("aria-selected")).toBe("true");
    expect([tabs(), shown()]).toEqual([[hear], hear]);
    const schedule = await screen.findByRole("region", { name: `Schedule on #${red}` });
    await waitFor(() => expect(schedule.textContent).toContain("every 90 s · paused"));
    expect(within(schedule).getByRole("button", { name: "Resume" })).toBeDefined();
    // Opening from the parrot's view reuses the same tab.
    await searchAndChoose("red parrot", `a red parrot #${red}`);
    await openVerb("hear", `a red parrot (#${red})`);
    expect([tabs(), shown()]).toEqual([[hear], hear]);
    expect(await screen.findByRole("region", { name: `Schedule on #${red}` })).toBeDefined();

    // Resuming from the Tasks pane re-enables the schedule on the server.
    await userEvent.click(editorTab("Tasks"));
    await userEvent.click(within(row).getByRole("button", { name: `Resume task ${id}` }));
    await waitFor(() => expect(row.textContent).toMatch(/Next run: in /));
    expect(server.tasks.find((t) => t.id === id)).toMatchObject({ enabled: true, every: 90, owner: ALICE });
  });

  it("closes a verb's tab as it is deleted in the editor, and shows its object again without it", async () => {
    const server = await building();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await openVerb("fumble");
    await codeView(`Source of ${fumble}`);
    await openVerb("look");
    await codeView(`Source of ${look}`);
    await userEvent.click(within(row()).getByRole("tab", { name: fumble }));
    const panel = document.getElementById("panel-verb")!;
    await userEvent.click(within(panel).getByRole("button", { name: `More for ${fumble}` }));
    await userEvent.click(within(panel).getByRole("button", { name: "Delete" }));
    const log = screen.getByRole("log", { name: "The world" });
    expect(await within(log).findByText(`You deleted ${fumble}.`)).toBeDefined();
    expect([tabs(), shown()]).toEqual([[look], look]);
    expect(sent(server, "DELETE", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(1);
    const room = screen.getByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    await waitFor(() =>
      expect(within(within(room).getByRole("region", { name: "Verbs" })).queryByRole("button", { name: verbNamed("fumble") })).toBeNull(),
    );
  });

  // Every control in editor tabs and object lists has an accessible name scoped to its verb or object
  // so screen readers and test selectors can distinguish them.
  it("names each tab's controls for its verb, apart from every other tab's, shown or hidden", async () => {
    const server = await building();
    await openVerb("fumble");
    await codeView(`Source of ${fumble}`);
    await openVerb("look");
    await codeView(`Source of ${look}`);
    const named = (role: string, name: string) => screen.queryAllByRole(role, { name, hidden: true }).length;
    for (const verb of [fumble, look]) {
      expect(named("button", `Save verb ${verb}`)).toBe(1);
      expect(named("button", `Check ${verb}`)).toBe(1);
      expect(named("combobox", `History of ${verb}`)).toBe(1);
      expect(named("textbox", `Commands of ${verb} (one pattern per line, such as look at <thing>)`)).toBe(1);
      expect(named("button", `Commands of ${verb}`)).toBe(1); // Collapsible Commands toggle button.
      expect(named("textbox", `Source of ${verb}`)).toBe(1);
      expect(named("button", `More for ${verb}`)).toBe(1); // Verb-specific overflow menu button.
    }
    // Ensure no generic unscoped control names exist.
    for (const [role, name] of [
      ["button", "Save verb"],
      ["button", "Check"],
      ["combobox", "History"],
      ["button", "Commands"],
    ]) {
      expect(named(role, name)).toBe(0);
    }
    expect(server).toBeDefined();
  });

  it("names a verb in the objects pane for itself, apart from a property whose name starts with its own", async () => {
    const server = await building();
    const room = server.obj(FIRST_ROOM);
    room.props.close_msg = { value: "You close it.", owner: MERLIN, perms: "rc", defines: true };
    room.verbs.close = { source: "def close():\n    pass\n", commands: ["close <this>"], owner: MERLIN, perms: "rx", history: [] };
    await searchAndChoose("First", `The First Room #${FIRST_ROOM}`);
    const article = await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    await waitFor(() => expect(within(article).queryByText("close_msg")).not.toBeNull());
    const verbs = within(article).getByRole("region", { name: "Verbs" });
    // Verb button exposes the full #id.verb accessible name while displaying only the verb name.
    const close = within(verbs).getByRole("button", { name: `#${FIRST_ROOM}.close` });
    expect(close.textContent).toBe("close");
    expect(within(verbs).getByRole("button", { name: `Change perms of #${FIRST_ROOM}.close on The First Room` })).toBeDefined();
    expect(within(verbs).getByRole("list", { name: `Commands of #${FIRST_ROOM}.close` })).toBeDefined();
    // Property button has a distinct accessible name, and no button is named bare "close".
    expect(within(article).getByRole("button", { name: "Open close_msg in the editor" })).toBeDefined();
    expect(screen.queryAllByRole("button", { name: "close" })).toEqual([]);
    const names = within(article)
      .getAllByRole("button", { name: /close/ })
      .map((b) => b.getAttribute("aria-label") ?? b.textContent);
    expect(new Set(names).size).toBe(names.length);
    await userEvent.click(close);
    await codeView(`Source of #${FIRST_ROOM}.close`);
    // Permissions buttons in the editor header and object browser have distinct accessible names.
    expect(screen.getAllByRole("button", { name: `Change perms of #${FIRST_ROOM}.close` })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: `Change perms of #${FIRST_ROOM}.close on The First Room` })).toHaveLength(1);
  });

  it("has each Save in a form or a tab named for what it saves, as a screen reader gives it", async () => {
    const server = await building("alice");
    const polly = make(server, { parent: CHATTERBOX, name: "Polly", where: "here" });
    await searchAndChoose("Polly", `Polly #${polly.id}`);
    await openVerb("hear", `Polly (#${polly.id})`);
    await codeView(`Source of #${CHATTERBOX}.hear`);
    // When both Settings and a verb editor are open, each Save button has a specific accessible name rather than bare "Save".
    const settings = screen.getByRole("form", { name: "Settings of Polly" });
    const editor = screen.getByRole("tabpanel", { name: `#${CHATTERBOX}.hear` });
    const saves = screen.getAllByRole("button", { name: /^Save\b/ });
    expect(saves.map((b) => [b.textContent, settings.contains(b), editor.contains(b)])).toEqual([
      ["Save settings", true, false],
      [`Save verb #${CHATTERBOX}.hear`, false, true], // Verb name is visually hidden for screen readers.
    ]);
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    expect(within(settings).getByRole("button", { name: "Save settings" })).toBe(saves[0]);
    expect(within(editor).getByRole("button", { name: /^Save verb/ })).toBe(saves[1]);
  });

  // The editor tab strip reuses `.paneTabs` horizontal scroll and keyboard touch-action rules without adding its own.
  it("scrolls sideways as the panes' tabs do, on a phone's width too, by their rules alone", async () => {
    atWidth(390);
    startIn("build");
    mockServer({ loggedIn: "merlin" });
    render(<App />);
    await userEvent.click(within(await screen.findByRole("tablist", { name: "Panes" })).getByRole("tab", { name: "Objects" }));
    await openVerb("fumble");
    await codeView(`Source of ${fumble}`);
    expect(row().classList).toContain(styles.paneTabs);
    expect(row().classList).toContain(styles.editorTabs);
    const css = await stylesheet("Workspace.module.css");
    expect(cssRule(css, ".paneTabs")).toMatchObject({ "overflow-x": "auto", "overscroll-behavior-x": "contain" });
    expect(cssRule(css, ':global(:root[data-keyboard="open"]) .paneTabs')).toEqual({ "touch-action": "pan-x pinch-zoom" });
    for (const selector of [".editorTabs", ".editorTab", ".editorTab .tabClose", ".editorPanel"]) {
      const rule = cssRule(css, selector);
      expect(Object.keys(rule).filter((p) => /^(overflow|overscroll|touch-action)/.test(p)), selector).toEqual([]);
    }
  });

  // On touch screens, focusing the code editor opens the virtual keyboard, so switching tabs skips
  // auto-focus (`mayFocus`). With a mouse, switching tabs focuses the editor.
  for (const pointer of ["coarse", "fine"] as const) {
    it(`shows a verb open already without focusing its editor on a touch screen, with a ${pointer} pointer`, async () => {
      await building("merlin", pointer);
      await openVerb("fumble");
      const view = await codeView(`Source of ${fumble}`);
      await openVerb("look");
      await codeView(`Source of ${look}`);
      await openVerb("fumble"); // Re-select from the verb list.
      expect(shown()).toBe(fumble);
      expect(view.hasFocus).toBe(pointer === "fine");
      await userEvent.click(within(row()).getByRole("tab", { name: look }));
      expect((await codeView(`Source of ${look}`)).hasFocus).toBe(pointer === "fine");
    });
  }
});
