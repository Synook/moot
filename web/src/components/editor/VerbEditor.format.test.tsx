// Tests for server-side formatting in VerbEditor (button and Shift+Alt+F): single undoable edit,
// cursor preservation, syntax error diagnostics, in-flight deduplication, stale-response dropping, and read-only hiding.

import { undo } from "@codemirror/commands";
import type { EditorView } from "@codemirror/view";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ROOM, syntaxError, type MockServer } from "../../mock/server";
import { codeView, cursorLine, mockServer, sent, setCode } from "../../test/helpers";
import {
  ALREADY_FORMATTED,
  CHANGED_WHILE_FORMATTING,
  FORMATTED,
  FORMATTING,
  syntaxDiagnostic,
  VerbEditor,
} from "./VerbEditor";

const MESSY = "def look( ):\n    player.tell( this.name,this.description )   \n";
const TIDY = "def look():\n    player.tell(this.name, this.description)\n";
const LOOK = `#${ROOM}.look`;

/** Renders VerbEditor on ROOM.look as `who` and returns the mock server and CodeMirror view. */
async function opened(who: "merlin" | "alice" = "merlin"): Promise<{ server: MockServer; view: EditorView }> {
  const server = mockServer({ loggedIn: who });
  render(<VerbEditor target={{ object: ROOM, verb: "look", seq: 1 }} />);
  return { server, view: await codeView() };
}

const formatButton = () => screen.getByRole("button", { name: `Format ${LOOK}` });

/** Defers responses to `POST /api/format` until `release()` is called, counting requests as they arrive. */
function holdFormatting(server: MockServer): { asked: () => number; release: () => void } {
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  let asked = 0;
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input) === "/api/format") {
      asked += 1;
      await held;
    }
    return server.fetch(input, init);
  });
  return { asked: () => asked, release: () => release() };
}

/** Dispatches a Shift+Alt+F keydown event matching how browsers report Alt-modified chords to CodeMirror. */
function pressFormatKeys(view: EditorView): boolean {
  const event = new KeyboardEvent("keydown", {
    key: "F",
    code: "KeyF",
    keyCode: 70,
    shiftKey: true,
    altKey: true,
    bubbles: true,
    cancelable: true,
  });
  view.contentDOM.dispatchEvent(event);
  return event.defaultPrevented;
}

describe("VerbEditor's Format", () => {
  it("puts the server's formatted code in place as one change, which one undo takes back, saving nothing", async () => {
    const { server, view } = await opened();
    setCode(view, MESSY);
    await userEvent.click(formatButton());
    await waitFor(() => expect(view.state.doc.toString()).toBe(TIDY));
    expect(sent(server, "POST", "/api/format").map((r) => r.body)).toEqual([{ source: MESSY }]);
    expect(screen.getByRole("status").textContent).toBe(FORMATTED);
    expect(screen.getByTitle("Not saved")).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`)).toEqual([]);
    act(() => void undo(view));
    expect(view.state.doc.toString()).toBe(MESSY);
    // Subsequent typing forms a separate undo step.
    await userEvent.click(formatButton());
    await waitFor(() => expect(view.state.doc.toString()).toBe(TIDY));
    act(() => view.dispatch({ changes: { from: TIDY.length, insert: "#" }, userEvent: "input.type" }));
    act(() => void undo(view));
    expect(view.state.doc.toString()).toBe(TIDY);
    act(() => void undo(view));
    expect(view.state.doc.toString()).toBe(MESSY);
    // Already formatted code stays unchanged and reports ALREADY_FORMATTED.
    act(() => setCode(view, TIDY));
    await userEvent.click(formatButton());
    await screen.findByText(ALREADY_FORMATTED);
    expect(view.state.doc.toString()).toBe(TIDY);
  });

  it("keeps the cursor on its line, at its column, or at the line's end where the line is shorter now", async () => {
    const { view } = await opened();
    setCode(view, MESSY);
    const second = view.state.doc.line(2);
    act(() => view.dispatch({ selection: { anchor: second.from + 16 } })); // cursor after "player.tell( th"
    await userEvent.click(formatButton());
    await waitFor(() => expect(view.state.doc.toString()).toBe(TIDY));
    expect(cursorLine(view)).toBe(2);
    expect(view.state.selection.main.head - view.state.doc.line(2).from).toBe(16);
    // Cursor at the end of a shortened line clamps to the new line end.
    act(() => setCode(view, MESSY));
    act(() => view.dispatch({ selection: { anchor: view.state.doc.line(2).to } }));
    await userEvent.click(formatButton());
    await waitFor(() => expect(view.state.doc.toString()).toBe(TIDY));
    expect(view.state.selection.main.head).toBe(view.state.doc.line(2).to);
  });

  it("says a syntax error where problems are said, marks its line, and leaves the code alone", async () => {
    const { view } = await opened();
    const broken = "x = 1\ndef look()\n    pass\n";
    setCode(view, broken);
    await userEvent.click(formatButton());
    const told = syntaxError(2);
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe(told));
    expect(view.state.doc.toString()).toBe(broken);
    const list = screen.getByRole("list", { name: `Diagnostics of ${LOOK}` });
    expect(within(list).getByRole("listitem").textContent).toBe(`Error, line 2, column 1: ${told} (invalid-syntax)`);
    await waitFor(() => {
      expect(view.dom.querySelectorAll(".cm-lint-marker-error")).toHaveLength(1);
      expect(view.dom.querySelector(".cm-lintRange-error")?.textContent).toBe("def look()"); // marks the full line
    });
    expect(syntaxDiagnostic(broken, 2, told)).toMatchObject({ line: 2, col: 1, end_line: 2, end_col: 11 });
    // Fixing the syntax allows formatting and clears the diagnostic.
    act(() => setCode(view, "x = 1\ndef look( ):\n    pass\n"));
    await userEvent.click(formatButton());
    await screen.findByText(FORMATTED);
    expect(screen.queryByRole("list", { name: `Diagnostics of ${LOOK}` })).toBeNull();
  });

  it("says what went wrong when the server can't format it, and leaves the code alone", async () => {
    const { server, view } = await opened();
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) =>
      url.pathname === "/api/format"
        ? [503, { error: "The formatter is busy. Try again in a moment." }]
        : handle(method, url, body),
    );
    setCode(view, MESSY);
    await userEvent.click(formatButton());
    await screen.findByText("Not formatted: The formatter is busy. Try again in a moment.");
    expect(view.state.doc.toString()).toBe(MESSY);
    expect(screen.queryByRole("list", { name: `Diagnostics of ${LOOK}` })).toBeNull();
  });

  it("shows it is busy while the server formats, and a second press does nothing", async () => {
    const { server, view } = await opened();
    const held = holdFormatting(server);
    setCode(view, MESSY);
    const button = formatButton();
    await userEvent.click(button);
    await waitFor(() => expect(button.getAttribute("aria-disabled")).toBe("true"));
    expect(button.classList.contains("busy")).toBe(true);
    expect(button.querySelector(".spinner")).not.toBeNull();
    expect((button as HTMLButtonElement).disabled).toBe(false); // keeps focus via aria-disabled instead of native disabled
    expect(screen.getByRole("status").textContent).toBe(FORMATTING);
    await userEvent.click(button);
    expect(pressFormatKeys(view)).toBe(true); // shortcut is consumed while busy without sending a second request
    expect(held.asked()).toBe(1);
    held.release();
    await waitFor(() => expect(view.state.doc.toString()).toBe(TIDY));
    expect(button.getAttribute("aria-disabled")).toBeNull();
    expect(button.querySelector(".spinner")).toBeNull();
    expect(held.asked()).toBe(1);
  });

  it("drops an answer that comes back after the code changed, so that nothing typed is lost", async () => {
    const { server, view } = await opened();
    const held = holdFormatting(server);
    setCode(view, MESSY);
    await userEvent.click(formatButton());
    await waitFor(() => expect(held.asked()).toBe(1));
    const typed = MESSY + "# more\n";
    act(() => view.dispatch({ changes: { from: MESSY.length, insert: "# more\n" }, userEvent: "input.type" }));
    held.release();
    await screen.findByText(CHANGED_WHILE_FORMATTING);
    expect(view.state.doc.toString()).toBe(typed);
  });

  it("drops a syntax error that comes back after the code changed, since its line may have moved", async () => {
    const { server, view } = await opened();
    const held = holdFormatting(server);
    setCode(view, "def look()\n    pass\n");
    await userEvent.click(formatButton());
    await waitFor(() => expect(held.asked()).toBe(1));
    act(() => view.dispatch({ changes: { from: 0, insert: "x = 1\n" }, userEvent: "input.type" }));
    held.release();
    await screen.findByText(CHANGED_WHILE_FORMATTING);
    expect(screen.queryByRole("list", { name: `Diagnostics of ${LOOK}` })).toBeNull();
  });

  it("formats with Shift+Alt+F in the code, as Format does", async () => {
    const { server, view } = await opened();
    setCode(view, MESSY);
    view.focus();
    let taken = false;
    act(() => void (taken = pressFormatKeys(view)));
    expect(taken).toBe(true);
    await waitFor(() => expect(view.state.doc.toString()).toBe(TIDY));
    expect(sent(server, "POST", "/api/format")).toHaveLength(1);
    act(() => void undo(view));
    expect(view.state.doc.toString()).toBe(MESSY);
  });

  it("has no Format on a verb the player can only read, and Shift+Alt+F asks nothing there", async () => {
    const { server, view } = await opened("alice"); // Alice has read-only access to Merlin's ROOM.look
    expect(screen.getByText("read-only")).toBeDefined();
    expect(screen.queryByRole("button", { name: /^Format/ })).toBeNull();
    expect(screen.getByRole("button", { name: /^Save verb/ })).toBeDefined();
    let taken = true;
    act(() => void (taken = pressFormatKeys(view)));
    expect(taken).toBe(false);
    await new Promise((settled) => setTimeout(settled, 50));
    expect(sent(server, "POST", "/api/format")).toEqual([]);
  });
});
