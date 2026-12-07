// Tests for Python autocomplete in VerbEditor: builtins, verb locals/parameters, `this.` members,
// suppression in strings/comments/read-only/history views, builtin docs/reference links, and keymap isolation.

import {
  acceptCompletion,
  completionKeymap,
  completionStatus,
  currentCompletions,
  startCompletion,
} from "@codemirror/autocomplete";
import { defaultKeymap, historyKeymap, indentWithTab } from "@codemirror/commands";
import { EditorSelection } from "@codemirror/state";
import { EditorView, type KeyBinding } from "@codemirror/view";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { CodeEditor, type CodeCompletion } from "../../editor/CodeEditor";
import { infoPosition } from "../../editor/completion";
import { ALICE, FIRST_ROOM, MOCK_BUILTINS, ROOM, type MockServer } from "../../mock/server";
import { builtinsOf } from "../../moot";
import { clickPrevented, codeView, mockServer, sent, startIn, verbNamed } from "../../test/helpers";
import { TextEditor } from "./TextEditor";
import { VerbEditor, type EditorTarget } from "./VerbEditor";

const target = (t: Omit<EditorTarget, "seq">, seq = 1): EditorTarget => ({ ...t, seq });

/** Returns labels of currently offered completions. */
const offered = (view: EditorView) => currentCompletions(view.state).map((c) => c.label);

/** Returns the editor document text. */
const text = (view: EditorView) => view.state.doc.toString();

/** Replaces the editor text, moves the cursor to the end, and focuses without triggering autocomplete. */
function place(view: EditorView, source: string) {
  view.dispatch({
    changes: { from: 0, to: view.state.doc.length, insert: source },
    selection: EditorSelection.cursor(source.length),
  });
  view.focus();
}

/** Renders VerbEditor for ROOM.look as Merlin with `source` loaded and cursor at the end. */
async function editing(source: string): Promise<{ server: MockServer; view: EditorView }> {
  const server = mockServer({ loggedIn: "merlin" });
  render(<VerbEditor target={target({ object: ROOM, verb: "look" })} builtins={MOCK_BUILTINS} />);
  const view = await codeView();
  place(view, source);
  return { server, view };
}

/** Waits until autocomplete opens and returns the offered labels. */
async function opened(view: EditorView): Promise<string[]> {
  await waitFor(() => expect(offered(view)).not.toEqual([]), { timeout: 2000 });
  return offered(view);
}

/** Waits past the autocomplete trigger delay and asserts no completion popup opened. */
async function staysClosed(view: EditorView) {
  await new Promise((settled) => setTimeout(settled, 300));
  expect(offered(view)).toEqual([]);
  expect(completionStatus(view.state)).toBeNull();
}

/** Short pause after autocomplete opens before sending acceptance keys. */
const aMoment = () => new Promise((settled) => setTimeout(settled, 100));

/** Triggers explicit completion via Ctrl+Space. */
const askToComplete = () => userEvent.keyboard("{Control>} {/Control}");

/** Counts GET requests for object `id` (from the schedule control and `this.` completions). */
const viewsOf = (server: MockServer, id: number) => sent(server, "GET", `/api/objects/${id}`).length;

/** Builtin names available in verbs (excludes console eval-only globals `player`, `me`, `here`). */
const BUILTINS_IN_A_VERB = MOCK_BUILTINS.map((b) => b.name).filter((name) => !["player", "me", "here"].includes(name));

describe("the verb editor's completion", () => {
  it("completes the builtins as they are typed, as the console's list names them, but me and here", async () => {
    const { view } = await editing("def look():\n    ");
    await userEvent.keyboard("cr");
    expect(await opened(view)).toEqual(["create"]);
    await aMoment();
    await userEvent.keyboard("{Enter}");
    expect(text(view)).toBe("def look():\n    create");

    await userEvent.keyboard("(");
    await askToComplete();
    const all = await opened(view);
    // Exclude exception classes unless completing after except/raise or typing their name.
    const functions = BUILTINS_IN_A_VERB.filter((name) => !/^[A-Z]/.test(name));
    expect(all).toEqual(expect.arrayContaining([...functions, "this", "player", "look", "None", "not"]));
    expect(all).not.toContain("PermissionError");
    expect(all).not.toContain("me");
    expect(all).not.toContain("here");
    expect(all.filter((name) => name === "player")).toHaveLength(1); // deduplicated between verb parameter and server builtins
  });

  it("offers Python's words first, and only what starts with what is typed: None, and no error class", async () => {
    const { view } = await editing("def look():\n    x = ");
    await userEvent.keyboard("None");
    expect(await opened(view)).toEqual(["None"]); // does not fuzzy-match exception names like ModuleNotFoundError
    place(view, "def look():\n    x = ");
    await userEvent.keyboard("No");
    expect((await opened(view))[0]).toBe("None");
    place(view, "def look():\n    raise ");
    await userEvent.keyboard("Perm");
    expect(await opened(view)).toEqual(["PermissionError"]);
    place(view, "def look():\n    try:\n        pass\n    except ");
    await askToComplete();
    expect((await opened(view)).slice(0, 2)).toEqual(["PermissionError", "Failure"]); // exception classes sort first after `except`
    place(view, "def look():\n    ");
    await userEvent.keyboard("re");
    expect(await opened(view)).toEqual(["return", "recycle"]); // keyword ranks ahead of builtin
  });

  it("completes the verb's parameters and its local names", async () => {
    const { view } = await editing(
      "def look(thing):\n    total = 0\n    for item in thing.contents:\n        ",
    );
    await userEvent.keyboard("th");
    expect(await opened(view)).toEqual(expect.arrayContaining(["thing", "this"]));
    await userEvent.keyboard(" = to");
    expect(await opened(view)).toContain("total");
    await userEvent.keyboard(" + it");
    expect(await opened(view)).toContain("item");
  });

  it("completes this's properties and verbs after this., asking for its object's view once", async () => {
    const { server, view } = await editing("def look():\n    ");
    const before = viewsOf(server, ROOM);
    await userEvent.keyboard("this.");
    const members = await opened(view);
    // Includes the room's own members and those inherited from the root object.
    expect(members).toEqual(expect.arrayContaining(["exits", "look", "description", "aliases", "describe"]));
    expect(members).not.toContain("ask");
    expect(members).not.toContain("player");
    await userEvent.keyboard("ex");
    await waitFor(() => expect(offered(view)).toEqual(["exits"]));
    await aMoment();
    await userEvent.keyboard("{Tab}");
    expect(text(view)).toBe("def look():\n    this.exits");

    await userEvent.keyboard("{Enter}this.d");
    expect(await opened(view)).toEqual(expect.arrayContaining(["description", "describe"]));
    expect(viewsOf(server, ROOM)).toBe(before + 1);
  });

  it("completes nothing after another name's dot, asked for or not", { timeout: 20_000 }, async () => {
    const { server, view } = await editing("def look():\n    ");
    const before = viewsOf(server, ROOM);
    for (const typed of ["player.", "player.lo", "x.this.", "'text'.", "thisx."]) {
      place(view, `def look():\n    `);
      await userEvent.keyboard(typed);
      await staysClosed(view);
      await askToComplete();
      await staysClosed(view);
    }
    expect(viewsOf(server, ROOM)).toBe(before);
  });

  it("asks afresh for the members of the object of the next verb opened", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const { rerender } = render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    place(await codeView(), "def look():\n    ");
    const room = viewsOf(server, ROOM);
    await userEvent.keyboard("this.");
    expect(await opened(await codeView())).not.toContain("fumble");
    expect(viewsOf(server, ROOM)).toBe(room + 1);

    rerender(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" }, 2)} />);
    await screen.findByRole("textbox", { name: `Source of #${FIRST_ROOM}.fumble` });
    const view = await codeView();
    place(view, "def fumble():\n    ");
    const asked = viewsOf(server, FIRST_ROOM);
    await userEvent.keyboard("this.");
    expect(await opened(view)).toEqual(expect.arrayContaining(["fumble", "look", "exits"]));
    expect(viewsOf(server, FIRST_ROOM)).toBe(asked + 1);
    expect(viewsOf(server, ROOM)).toBe(room + 1); // ROOM is not fetched again
  });

  it("completes nothing in a string or a comment", { timeout: 30_000 }, async () => {
    const { server, view } = await editing("def look():\n    ");
    const asked = viewsOf(server, ROOM);
    for (const before of ['x = "', "x = '''\n", 'x = f"{1}', "# ", "x = 1  # see "]) {
      for (const typed of ["as", "this."]) {
        place(view, `def look():\n    ${before}`);
        await userEvent.keyboard(typed);
        await staysClosed(view);
        await askToComplete();
        await staysClosed(view);
      }
    }
    expect(viewsOf(server, ROOM)).toBe(asked);
  });

  it("completes nothing in a verb the player may not change", { timeout: 10_000 }, async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} builtins={MOCK_BUILTINS} />);
    const view = await codeView();
    const asked = viewsOf(server, ROOM);
    expect(view.state.readOnly).toBe(true);
    for (const at of ["    tar", "target = thing or ", "target.des"]) {
      view.dispatch({ selection: EditorSelection.cursor(text(view).indexOf(at) + at.length) });
      view.focus();
      await askToComplete();
      await staysClosed(view);
    }
    expect(viewsOf(server, ROOM)).toBe(asked);
  });

  it("completes nothing while a past version is shown, and again once the current one is", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} builtins={MOCK_BUILTINS} />);
    const view = await codeView();
    place(view, "def look():\n    ");
    await userEvent.keyboard("as");
    await opened(view);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /^History of/ }), "1");
    expect(offered(view)).toEqual([]); // completion closes when viewing a past version
    const old = await codeView("Version 1 of #3.look");
    expect(old.state.readOnly).toBe(true);
    old.focus();
    await askToComplete();
    await staysClosed(old);
    startCompletion(view); // hidden draft editor also ignores completion while viewing history
    await staysClosed(view);

    await userEvent.click(screen.getByRole("button", { name: /^Back to the current version/ }));
    view.focus();
    await askToComplete();
    expect(await opened(view)).toContain("ask");
  });
});

describe("the verb editor's builtins, with their signatures", () => {
  /** Waits for the autocomplete documentation panel to appear. */
  const info = () =>
    waitFor(() => {
      const found = document.querySelector<HTMLElement>(".cm-tooltip-autocomplete .cm-completionInfo");
      expect(found).not.toBeNull();
      return found!;
    });

  it("shows a builtin's signature after its name, its doc beside the list, and opens its entry in the Guide pane", async () => {
    const onGuide = vi.fn();
    mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} builtins={MOCK_BUILTINS} onGuide={onGuide} />);
    const view = await codeView();
    place(view, "def look():\n    ");
    await userEvent.keyboard("name_");
    expect(await opened(view)).toEqual(["name_of"]);
    const [option] = currentCompletions(view.state);
    expect([option.detail, option.type]).toEqual(["(obj: Obj) -> str", "function"]);
    const shown = await info();
    expect(shown.querySelector("code")?.textContent).toBe("name_of(obj: Obj) -> str");
    expect(shown.querySelector("p")?.textContent).toBe(
      "Returns what the object's get_display_name returns, or its name if that verb raises an error or doesn't return a string.",
    );
    const link = within(shown).getByRole("link", { name: "See the reference" });
    expect([link.getAttribute("href"), link.getAttribute("target"), link.getAttribute("rel")]).toEqual([
      "/guide/reference/builtins#name_of",
      "moot-guides",
      "opener",
    ]);
    // Pressing the reference link keeps editor focus and completion open until click fires.
    expect(fireEvent.mouseDown(link)).toBe(false);
    expect(view.hasFocus).toBe(true);
    expect(clickPrevented(link)).toBe(true);
    expect(onGuide).toHaveBeenCalledWith("/guide/reference/builtins#name_of");
    expect(offered(view)).toEqual([]);
    expect(text(view)).toBe("def look():\n    name_");

    // Signatures that do not start with the symbol name (e.g. classes) are shown in full.
    place(view, "def look():\n    raise ");
    await userEvent.keyboard("Perm");
    expect(await opened(view)).toEqual(["PermissionError"]);
    expect(currentCompletions(view.state)[0].detail).toBe("class PermissionError(OSError)");
  });

  it("leaves a click on the link to the browser, in the guides' tab, with no Guide pane to open it in", async () => {
    render(
      <CodeEditor
        doc="x = "
        docKey={1}
        readOnly={false}
        diagnostics={[]}
        label="Code"
        completion={{ builtins: MOCK_BUILTINS, members: () => Promise.resolve(null) }}
      />,
    );
    const view = EditorView.findFromDOM(screen.getByRole("textbox", { name: "Code" }))!;
    place(view, "x = ");
    await userEvent.keyboard("fork");
    expect(await opened(view)).toEqual(["fork"]);
    const link = within(await info()).getByRole("link", { name: "See the reference" });
    expect(clickPrevented(link)).toBe(false);
  });

  // Verify tooltip placement from measured boxes (jsdom has no layout): beside the list on desktop,
  // or below/above within 16px horizontal gutters on narrow viewports.
  it("puts a builtin's doc beside the list where it fits, and on a phone's width under it, inside the gutters", () => {
    const box = (left: number, top: number, width: number, height: number) => ({
      left,
      top,
      right: left + width,
      bottom: top + height,
    });
    const style = (s: string) =>
      Object.fromEntries(s.split("; ").map((d) => d.split(": ") as [string, string])) as Record<string, string>;
    // Desktop: enough space on the right of the list.
    const desktop = infoPosition(
      null,
      box(600, 400, 250, 40),
      box(600, 410, 250, 20),
      box(0, 0, 300, 90),
      box(0, 0, 1440, 900),
    );
    expect(desktop.class).toBe("cm-completionInfo-right");
    expect(style(desktop.style)).toEqual({ top: "10px", "max-width": "400px" });
    // Near the right edge: flip to the left side.
    const left = infoPosition(
      null,
      box(1150, 400, 250, 40),
      box(1150, 400, 250, 20),
      box(0, 0, 300, 90),
      box(0, 0, 1440, 900),
    );
    expect(left.class).toBe("cm-completionInfo-left");

    // Narrow 390px viewport: place below the list, clamped to 16px horizontal gutters.
    const phone = box(0, 0, 390, 844);
    const below = infoPosition(null, box(64, 430, 250, 22), box(64, 430, 250, 22), box(0, 0, 360, 110), phone);
    expect(below.class).toBe("cm-completionInfo-below");
    const at = style(below.style);
    expect(at).toEqual({ top: "26px", left: "-48px", "max-width": "358px" }); // 4px below list, aligned to x = 16
    const [x, width] = [64 + parseFloat(at.left), Math.min(360, parseFloat(at["max-width"]))];
    expect([x, x + width]).toEqual([16, 374]);
    // Narrow info panel aligns to the list's left edge.
    const narrow = style(
      infoPosition(null, box(64, 430, 250, 22), box(64, 430, 250, 22), box(0, 0, 200, 60), phone).style,
    );
    expect(narrow.left).toBe("0px");
    // Near viewport bottom: place above the list.
    const above = infoPosition(null, box(64, 760, 250, 44), box(64, 760, 250, 22), box(0, 0, 300, 110), phone);
    expect(above.class).toBe("cm-completionInfo-above");
    expect(style(above.style).bottom).toBe("48px");
    // Account for CSS transform scaling when computing pixel offsets.
    const tooltip = { offsetWidth: 500, offsetHeight: 44 } as HTMLElement;
    const scaled = style(
      infoPosition(null, box(64, 430, 250, 22), box(64, 430, 250, 22), box(0, 0, 360, 110), phone, tooltip).style,
    );
    expect(scaled.left).toBe("-96px");
    // Offset by clientLeft to position relative to the list's inner border edge.
    const bordered = { offsetWidth: 250, offsetHeight: 22, clientLeft: 1 } as HTMLElement;
    const inside = style(
      infoPosition(null, box(64, 430, 250, 22), box(64, 430, 250, 22), box(0, 0, 360, 110), phone, bordered).style,
    );
    expect(inside.left).toBe("-49px");
  });

  it("completes the names of a server older than the signatures, with none", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} builtins={builtinsOf(["ask", "me"])} />);
    const view = await codeView();
    place(view, "def look():\n    ");
    await userEvent.keyboard("as");
    expect(await opened(view)).toEqual(["as", "assert", "ask"]);
    const ask = currentCompletions(view.state).find((c) => c.label === "ask")!;
    expect([ask.type, ask.detail, ask.info]).toEqual(["function", undefined, undefined]);
  });
});

describe("the verb editor's keys, with completion", () => {
  it("indents with Tab, and breaks the line with Enter, while no completion is open", async () => {
    const { view } = await editing("def look():\n    x = 1");
    await userEvent.keyboard("{Enter}");
    expect(text(view)).toBe("def look():\n    x = 1\n    ");
    await userEvent.keyboard("{Tab}");
    expect(text(view)).toBe("def look():\n    x = 1\n        ");
    await userEvent.keyboard("{Shift>}{Tab}{/Shift}");
    expect(text(view)).toBe("def look():\n    x = 1\n    ");
    expect(offered(view)).toEqual([]);
  });

  it("takes the completion open with Tab, and closes it with Escape, which goes no further", async () => {
    const { view } = await editing("def look():\n    ");
    const escapes = vi.fn();
    const listen = (event: KeyboardEvent) => event.key === "Escape" && escapes();
    document.addEventListener("keydown", listen);
    try {
      await userEvent.keyboard("as");
      await opened(view);
      await aMoment();
      await userEvent.keyboard("{Escape}");
      expect(offered(view)).toEqual([]);
      expect(text(view)).toBe("def look():\n    as");
      expect(escapes).not.toHaveBeenCalled(); // Escape is consumed by completion and does not bubble to the workspace
      await userEvent.keyboard("{Escape}");
      expect(escapes).toHaveBeenCalledTimes(1); // with completion closed, Escape bubbles to the workspace

      await userEvent.keyboard("k");
      expect(await opened(view)).toContain("ask");
      await aMoment();
      await userEvent.keyboard("{Tab}");
      expect(text(view)).toBe("def look():\n    ask");
    } finally {
      document.removeEventListener("keydown", listen);
    }
  });

  it("saves with Ctrl+Enter and Ctrl+S while a completion is open", async () => {
    const { server, view } = await editing("def look():\n    ");
    for (const key of ["{Enter}", "s"]) {
      await userEvent.keyboard("as");
      await opened(view);
      await userEvent.keyboard(`{Control>}${key}{/Control}`);
      await waitFor(() => expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`)).not.toHaveLength(0));
      await screen.findByText(/^Saved/);
      server.requests.length = 0;
      place(view, "def look():\n    ");
    }
  });

  it("takes none of the editor's own keys while no completion is open", async () => {
    const { view } = await editing("def look():\n    x = 1");
    const keys = (b: KeyBinding) => [b.key, b.mac, b.win, b.linux].filter((k): k is string => k !== undefined);
    const own = new Set([...defaultKeymap, ...historyKeymap, indentWithTab].flatMap(keys));
    own.add("Mod-Enter").add("Mod-s");
    // Every completion binding that overlaps editor keymaps returns false when closed; the remaining bindings only open completion.
    const completions: KeyBinding[] = [...completionKeymap, { key: "Tab", run: acceptCompletion }];
    const theirs: string[] = [];
    for (const binding of completions) {
      const shared = keys(binding).filter((k) => own.has(k));
      if (shared.length > 0) expect([shared, binding.run!(view)]).toEqual([shared, false]);
      else theirs.push(...keys(binding));
    }
    expect(theirs).toEqual(["Ctrl-Space", "Alt-`", "Alt-i"]); // Ctrl+Space, plus macOS Alt+` and Alt+I
  });
});

describe("the editor's completion, by language", () => {
  const completion: CodeCompletion = { builtins: MOCK_BUILTINS, members: () => Promise.resolve(null) };

  it("completes in Python given what to complete, and in nothing else: not JSON, nor text", async () => {
    const made = (language: "python" | "json" | "text", given?: CodeCompletion) => {
      const name = `A ${language} editor${given ? "" : " with nothing to complete"}`;
      render(
        <CodeEditor
          doc="x = "
          docKey={1}
          language={language}
          readOnly={false}
          diagnostics={[]}
          label={name}
          completion={given}
        />,
      );
      const view = EditorView.findFromDOM(screen.getByRole("textbox", { name }))!;
      view.dispatch({ selection: EditorSelection.cursor(4) });
      return view;
    };
    const python = made("python", completion);
    expect(startCompletion(python)).toBe(true);
    expect(await opened(python)).toContain("ask");
    const bare = made("python");
    startCompletion(bare);
    await staysClosed(bare);
    // JSON and plain text modes disable completion entirely.
    expect(startCompletion(made("json", completion))).toBe(false);
    expect(startCompletion(made("text", completion))).toBe(false);
  });

  it("completes nothing in a property's JSON, nor in its text", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ALICE).props.scores = { value: { chess: 3 }, owner: ALICE, perms: "rw", defines: true };
    server.obj(ALICE).props.motto = { value: "Carpe diem.", owner: ALICE, perms: "rw", defines: true };
    const { unmount } = render(<TextEditor target={{ object: ALICE, prop: "scores", json: true, seq: 1 }} />);
    const json = await codeView(`JSON of #${ALICE}.scores`);
    expect(json.state.readOnly).toBe(false);
    expect(startCompletion(json)).toBe(false);
    place(json, '{"chess": 3, "as');
    await userEvent.keyboard("k");
    await staysClosed(json);
    unmount();

    render(<TextEditor target={{ object: ALICE, prop: "motto", seq: 1 }} />);
    const motto = await codeView(`Text of #${ALICE}.motto`);
    expect(startCompletion(motto)).toBe(false);
  });
});

describe("the workspace's verb editor", () => {
  it("completes the builtins the console's command list names, and Escape closes the completion alone", async () => {
    startIn("build");
    mockServer({ loggedIn: "merlin" });
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(/^Connected as/);
    const verbs = await screen.findByRole("region", { name: "Verbs" });
    await userEvent.click(within(verbs).getByRole("button", { name: verbNamed("fumble") }));
    const view = await codeView(`Source of #${FIRST_ROOM}.fumble`);
    place(view, `${text(view)}    `);
    await userEvent.keyboard("co");
    expect(await opened(view)).toEqual(expect.arrayContaining(["confirm", "connected_players"]));
    await aMoment();
    await userEvent.keyboard("{Escape}");
    expect(offered(view)).toEqual([]);
    expect(view.hasFocus).toBe(true); // focus remains in the editor
    await userEvent.keyboard("{Escape}");
    expect(view.hasFocus).toBe(false); // second Escape returns focus to the console
  });

  it("opens a builtin's entry in the reference in the Guide pane, from its completion", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "merlin" });
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(/^Connected as/);
    const verbs = await screen.findByRole("region", { name: "Verbs" });
    await userEvent.click(within(verbs).getByRole("button", { name: verbNamed("fumble") }));
    const view = await codeView(`Source of #${FIRST_ROOM}.fumble`);
    place(view, `${text(view)}    `);
    await userEvent.keyboard("make_");
    expect(await opened(view)).toEqual(["make_text"]);
    expect(currentCompletions(view.state)[0].detail).toBe("(template: str, /, **fields: Any) -> Text");
    const info = await waitFor(() => {
      const found = document.querySelector<HTMLElement>(".cm-completionInfo");
      expect(found).not.toBeNull();
      return found!;
    });
    await userEvent.click(within(info).getByRole("link", { name: "See the reference" }));
    const panel = document.getElementById("panel-guide")!;
    const builtins = await within(panel).findByRole("article", { name: "Builtins" });
    const entry = within(builtins).getByRole("heading", { level: 2, name: "make_text" });
    await waitFor(() => expect(document.activeElement).toBe(entry));
    expect(screen.getByRole("tab", { name: "Guide" }).getAttribute("aria-selected")).toBe("true");
    expect(sent(server, "GET", "/guide/reference/builtins").length).toBeGreaterThan(0);
    expect(text(view)).toMatch(/make_$/); // draft text remains untouched
  });
});
