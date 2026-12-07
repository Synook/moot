// Tests touch-device UX invariants: `:hover` styles scoped to `@media (hover: hover)`,
// touch taps releasing focus on chips, 16px minimum input font size on coarse pointers to prevent iOS zoom,
// and suppressing auto-focus of the command line/editor on coarse pointers unless initiated directly.

import { EditorView } from "@codemirror/view";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { ALICE, FIRST_ROOM, ROCK } from "../../mock/server";
import { atWidth, cssMedia, cssRule, mockServer, setCode, startIn, stylesheets, verbNamed } from "../../test/helpers";
import type { Mode } from "./Workspace";

const HOVER = "(hover: hover)";

/** Renders the app in play mode as Alice with room events enabled and runs `look`. */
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

/** Simulates a mobile touch tap sequence (pointerdown, focus, pointerup, click). */
function tap(target: HTMLElement) {
  fireEvent.pointerDown(target, { pointerType: "touch" });
  target.focus(); // browsers focus tappable elements before dispatching click
  fireEvent.pointerUp(target, { pointerType: "touch" });
  fireEvent.click(target, { detail: 1 });
}

describe("hover, under a pointer that hovers only", () => {
  it("is in no stylesheet but within @media (hover: hover)", async () => {
    const sheets = await stylesheets();
    expect(Object.keys(sheets)).toContain("styles/global.css");
    const loose = Object.entries(sheets).flatMap(([file, css]) => {
      const outside = cssMedia(css, HOVER).outside.replace(/\/\*[\s\S]*?\*\//g, "");
      return outside.includes(":hover") ? [file] : [];
    });
    expect(loose).toEqual([]);
  });

  it("marks the chips there: the exits, the objects' chips, and the buttons", async () => {
    const sheets = await stylesheets();
    const hovered = (file: string, selector: string) => cssRule(cssMedia(sheets[file], HOVER).inside, selector);
    expect(hovered("components/console/Console.module.css", ".exit:hover")).toEqual({
      background: "var(--accent)",
      color: "var(--on-accent)",
    });
    expect(hovered("components/objects/ObjChip.module.css", "button.chip:hover::before")).toMatchObject({
      background: "var(--accent-soft)", // hover highlight applies to the ::before pill background
    });
    expect(hovered("styles/global.css", '.button:hover:not(:disabled, [aria-disabled="true"])')).toEqual({
      "border-color": "var(--accent)",
    });
    // Focus ring stays unconditional so external keyboards on touch devices still show it.
    expect(cssRule(sheets["styles/global.css"], ":focus-visible")).toMatchObject({ outline: "2px solid var(--accent)" });
    // Autocomplete rows highlight only the active selection, avoiding sticky hover states.
    expect(Object.keys(cssRule(sheets["components/console/Console.module.css"], ".suggestion"))).not.toContain("background");
  });
});

describe("a chip tapped", () => {
  it("lets go of the focus, and of the command line's: an exit tapped goes, and no keyboard opens", async () => {
    const { server, log } = await inTheRoom();
    const row = screen.getByRole("navigation", { name: "Exits" });
    const north = within(row).getByRole("button", { name: "north" });
    tap(north);
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "north" });
    await within(log).findByText("› north");
    expect(document.activeElement).toBe(document.body); // focus cleared from both chip and command line
    await within(log).findByRole("region", { name: "The Garden" });

    // Mouse clicks restore focus to the command line as usual.
    const south = await within(row).findByRole("button", { name: "south" });
    await userEvent.click(south);
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Command" }));
  });

  it("lets go of the focus when tapped, and keeps it, and its ring, when the keyboard pressed it", async () => {
    const { log } = await inTheRoom();
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "@examine rock{Enter}");
    const card = await within(log).findByRole("region", { name: `a grey rock (#${ROCK})` });
    const where = within(card).getByRole("button", { name: /The First Room$/ });
    tap(where);
    await waitFor(() => expect(screen.getByRole("article", { name: /^The First Room/ })).toBeDefined());
    expect(document.activeElement).not.toBe(where);

    // Keyboard Enter produces click with detail=0 and preserves focus even after a prior touch tap.
    const owner = within(card).getByRole("button", { name: /^#\d+ Merlin$/ });
    owner.focus();
    await userEvent.keyboard("{Enter}");
    await screen.findByRole("article", { name: /^Merlin \(#\d+\)$/ });
    expect(document.activeElement).toBe(owner);
  });

  it("keeps the focus when a mouse clicked it", async () => {
    const { log } = await inTheRoom();
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "@examine rock{Enter}");
    const card = await within(log).findByRole("region", { name: `a grey rock (#${ROCK})` });
    const owner = within(card).getByRole("button", { name: /^#\d+ Merlin$/ });
    fireEvent.pointerDown(owner, { pointerType: "mouse" });
    owner.focus();
    fireEvent.click(owner, { detail: 1 });
    expect(document.activeElement).toBe(owner);
  });
});

// Coarse pointers enforce >=16px font size on inputs and CodeMirror to prevent iOS Safari auto-zoom on focus.
describe("a field on a touch screen", () => {
  it("has text of at least 16px, within @media (pointer: coarse), the code editor's too", async () => {
    const sheets = await stylesheets();
    const { inside, outside } = cssMedia(sheets["styles/global.css"], "(pointer: coarse)");
    const rule = inside.match(/\n([^{}]*)\{([^}]*)\}/);
    expect(rule).not.toBeNull();
    const [, selector, body] = rule!;
    for (const field of ["input:not([type=\"checkbox\"])", "textarea", "select", ".cm-editor .cm-content"]) {
      expect(selector).toContain(field);
    }
    expect(body).toContain("font-size: max(16px, 1em)");
    expect(outside).not.toContain("max(16px");
  });
});

// On touch screens (coarse pointers), auto-focusing the command line opens the virtual keyboard.
// Verify it focuses only on explicit console/keyboard actions (tapping the transcript, submitting a line,
// typing elsewhere, Esc, Ctrl+B, or leaving eval mode) and not on navigation or background transitions.
describe("the command line on a touch screen", () => {
  /** Renders the app on a simulated coarse-pointer screen at `width` and waits for connection. */
  async function onATouchScreen(mode: Mode, who: "alice" | "merlin" = "alice", width = 1440) {
    atWidth(width, "coarse");
    startIn(mode);
    const server = mockServer({ loggedIn: who });
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(/^Connected as/);
    return { server, log, command: screen.getByRole("textbox", { name: "Command" }) };
  }

  /** Simulates tapping non-focusable text (touch pointer events followed by compatibility mouse/click events). */
  function tapText(target: HTMLElement) {
    fireEvent.pointerDown(target, { pointerType: "touch" });
    fireEvent.pointerUp(target, { pointerType: "touch" });
    fireEvent.mouseDown(target);
    fireEvent.mouseUp(target);
    fireEvent.click(target, { detail: 1 });
  }

  /** Switches simulated viewport back to a fine (mouse) pointer. */
  const mouse = (width = 1440) => atWidth(width, "fine");

  it("is not focused as the console opens, nor by the Build button, but by Ctrl+B", async () => {
    const { command } = await onATouchScreen("play");
    expect(document.activeElement).toBe(document.body);
    const build = screen.getByRole("button", { name: "Build" });
    // iOS-style click without focusing the button: mode toggles without opening the keyboard.
    fireEvent.click(build, { detail: 1 });
    expect(build.getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement).toBe(document.body);
    await userEvent.click(await screen.findByRole("button", { name: "Here" })); // move focus into the Objects pane
    tap(build); // Android-style tap focuses the button without stealing focus to the command line
    expect(build.getAttribute("aria-pressed")).toBe("false");
    expect(document.activeElement).toBe(build);
    // Ctrl+B implies a hardware keyboard is present, so it focuses the command line.
    build.blur();
    await userEvent.keyboard("{Control>}b{/Control}");
    expect(build.getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement).toBe(command);
    await userEvent.click(screen.getByRole("button", { name: "Here" }));
    await userEvent.keyboard("{Control>}b{/Control}");
    expect(build.getAttribute("aria-pressed")).toBe("false");
    expect(document.activeElement).toBe(command);

    // With a fine pointer, clicking Build focuses the command line.
    mouse();
    command.blur();
    fireEvent.click(build, { detail: 1 });
    expect(build.getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement).toBe(command);
  });

  it("is not focused as the editor's Close closes what it holds", async () => {
    const { command } = await onATouchScreen("build", "merlin");
    const open = async () => {
      const verbs = await screen.findByRole("region", { name: "Verbs" });
      await userEvent.click(within(verbs).getByRole("button", { name: verbNamed("fumble") }));
      await screen.findByRole("textbox", { name: `Source of #${FIRST_ROOM}.fumble` });
      return within(document.getElementById("panel-verb")!).getByRole("button", { name: "Close" });
    };
    tap(await open());
    expect(screen.queryByRole("textbox", { name: /^Source of/ })).toBeNull();
    expect(document.activeElement).not.toBe(command);

    mouse();
    tap(await open());
    expect(document.activeElement).toBe(command);
  });

  it("is not focused by Reconnect, nor as the window is focused again", async () => {
    const { server, log, command } = await onATouchScreen("play");
    server.closeSessions(ALICE, 4002, "An admin has disconnected you.");
    tap(await within(log).findByRole("button", { name: "Reconnect" }));
    await waitFor(() => expect(within(log).getAllByText(`Connected as Alice (#${ALICE}).`)).toHaveLength(2));
    expect(document.activeElement).not.toBe(command);

    // Simulate window focus with visible command line (jsdom leaves offsetParent null by default).
    Object.defineProperty(command, "offsetParent", { configurable: true, get: () => document.body });
    expect(document.activeElement).toBe(document.body);
    window.dispatchEvent(new FocusEvent("focus"));
    expect(document.activeElement).toBe(document.body);

    // With a fine pointer, both window focus and Reconnect focus the command line.
    mouse();
    window.dispatchEvent(new FocusEvent("focus"));
    expect(document.activeElement).toBe(command);
    command.blur();
    server.closeSessions(ALICE, 4002, "An admin has disconnected you again.");
    await userEvent.click(await within(log).findByRole("button", { name: "Reconnect" }));
    await waitFor(() => expect(within(log).getAllByText(`Connected as Alice (#${ALICE}).`)).toHaveLength(3));
    expect(document.activeElement).toBe(command);
  });

  it("is not focused by Use here, as the console takes the player back from another window", async () => {
    const { server, log, command } = await onATouchScreen("play");
    server.elsewhere();
    tap(await within(log).findByRole("button", { name: "Use here" }));
    await waitFor(() => expect(within(log).getAllByText(`Connected as Alice (#${ALICE}).`)).toHaveLength(2));
    expect(document.activeElement).not.toBe(command);
    mouse();
  });

  it("is not focused by the console's tab, one pane at a time on a phone", async () => {
    const { command } = await onATouchScreen("build", "alice", 390);
    const columnTab = (name: string) =>
      within(screen.getByRole("tablist", { name: "Panes" })).getByRole("tab", { name });
    tap(columnTab("Objects"));
    tap(columnTab("Console"));
    expect(columnTab("Console").getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).not.toBe(command);

    mouse(390);
    tap(columnTab("Objects"));
    tap(columnTab("Console"));
    expect(document.activeElement).toBe(command);
  });

  // Switching back to the Editor tab also skips auto-focusing CodeMirror on coarse pointers.
  for (const width of [1440, 390]) {
    it(`does not focus the code editor by the Editor tab, ${width} wide`, async () => {
      await onATouchScreen("build", "merlin", width);
      const verbs = await screen.findByRole("region", { name: "Verbs" });
      await userEvent.click(within(verbs).getByRole("button", { name: verbNamed("fumble") }));
      const source = await screen.findByRole("textbox", { name: `Source of #${FIRST_ROOM}.fumble` });
      // Use editor pane tabs in 3-column mode, or top-level pane tabs in 1-column mode.
      const choose =
        width === 1440
          ? () => {
              const tabs = within(screen.getByRole("tablist", { name: "Editor pane" }));
              tap(tabs.getByRole("tab", { name: "Tasks" }));
              tap(tabs.getByRole("tab", { name: "Editor" }));
            }
          : () => {
              const tabs = within(screen.getByRole("tablist", { name: "Panes" }));
              tap(tabs.getByRole("tab", { name: "Console" }));
              tap(tabs.getByRole("tab", { name: "Editor" }));
            };
      choose();
      expect(document.getElementById("panel-verb")!.hidden).toBe(false);
      expect(document.getElementById("pane-editor")!.dataset.active).toBe("true");
      expect(document.activeElement).not.toBe(source);

      mouse(width);
      choose();
      expect(document.activeElement).toBe(source);
    });
  }

  it("is focused by a tap on the transcript, keeps it as a line is sent, and is focused by keys", async () => {
    const { server, log, command } = await onATouchScreen("build");
    expect(document.activeElement).toBe(document.body);
    tapText(within(log).getByText(`Connected as Alice (#${ALICE}).`));
    expect(document.activeElement).toBe(command);
    await userEvent.keyboard("look{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "look" });
    expect(document.activeElement).toBe(command);
    // Typing a character or pressing Escape implies a hardware keyboard and focuses the command line.
    for (const key of ["l", "{Escape}"]) {
      tap(screen.getByRole("button", { name: "Here" }));
      expect(document.activeElement).not.toBe(command);
      await userEvent.keyboard(key);
      expect(document.activeElement).toBe(command);
    }
  });

  it("is focused as the code editor gives way to the plain field, with the line", async () => {
    const { log } = await onATouchScreen("play");
    tapText(within(log).getByText(`Connected as Alice (#${ALICE}).`));
    await userEvent.keyboard(";");
    await screen.findByTestId("eval-line");
    const view = EditorView.findFromDOM(screen.getByRole("textbox", { name: "Command" }))!;
    expect(view.hasFocus).toBe(true);
    setCode(view, "say hi");
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Command" }).tagName).toBe("INPUT"));
    const field = screen.getByRole("textbox", { name: "Command" });
    expect(field).toHaveProperty("value", "say hi");
    expect(document.activeElement).toBe(field);
  });
});
