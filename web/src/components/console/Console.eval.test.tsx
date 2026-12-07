// Tests `;` Python evaluation mode in the command line: CodeMirror handoff, completions,
// syntax-highlighted transcript output, errors, and non-programmer / prompt fallbacks.

import { CompletionContext, currentCompletions } from "@codemirror/autocomplete";
import { python } from "@codemirror/lang-python";
import { EditorState } from "@codemirror/state";
import { EditorView } from "@codemirror/view";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { builtinCompletions } from "../../editor/completion";
import { ALICE, commentOnly, MOCK_BUILTINS, NOT_PROGRAMMER } from "../../mock/server";
import { builtinsOf } from "../../moot";
import { mockServer, sent, setCode, startIn } from "../../test/helpers";
import { isCommandLine } from "../../viewport";

/** Render the app as Alice and wait for the console connection. */
async function connectedConsole(setUp?: (server: ReturnType<typeof mockServer>) => void) {
  startIn("play");
  const server = mockServer({ loggedIn: "alice" });
  setUp?.(server);
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  return { server, log };
}

/** Return the active command input (plain `<input>` or CodeMirror content). */
const commandLine = () => screen.getByRole("textbox", { name: "Command" });

/** Wait for and return the CodeMirror `EditorView` for `;` eval mode. */
async function evalView(): Promise<EditorView> {
  await screen.findByTestId("eval-line");
  const view = EditorView.findFromDOM(commandLine());
  if (!view) throw new Error("the command line is not a code editor");
  return view;
}

describe("Console, code to evaluate", () => {
  it("edits a line that starts with ; as code, sends it, and shows it and its value as code", async () => {
    const { server, log } = await connectedConsole();
    await userEvent.type(commandLine(), ";");
    const view = await evalView();
    expect(commandLine().tagName).not.toBe("INPUT");
    expect(view.hasFocus).toBe(true);
    expect(view.state.doc.toString()).toBe(";");
    expect(view.state.selection.main.head).toBe(1); // Caret positioned after `;`.
    await userEvent.keyboard("1 + 2");
    expect(view.state.doc.toString()).toBe(";1 + 2");
    await userEvent.keyboard("{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: ";1 + 2" });

    // Both the echoed expression and the `=> ` result render with Python syntax highlighting.
    const result = await within(log).findByText((_, el) => el?.tagName === "PRE" && el.textContent === "=> 3");
    expect(result.className).toMatch(/result/);
    expect(result.querySelector("code")).not.toBeNull();
    const echo = result.previousElementSibling as HTMLElement;
    expect(echo.textContent).toBe("› ;1 + 2");
    expect(echo.className).toMatch(/evalLine/);
    const code = echo.querySelector("code")!;
    // Token spans appear once the lazily loaded editor chunk renders highlighting.
    await waitFor(() => expect(code.querySelectorAll("span[class]").length).toBeGreaterThan(0));
    expect(within(code).getByText("1").className).not.toBe("");

    // After submission, the command line returns to an empty, focused plain input.
    const field = commandLine() as HTMLInputElement;
    expect(field.tagName).toBe("INPUT");
    expect(field.value).toBe("");
    expect(document.activeElement).toBe(field);
  });

  it("goes back to the plain field, with the line and the focus, once the line no longer starts with ;", async () => {
    await connectedConsole();
    await userEvent.type(commandLine(), ";");
    const view = await evalView();
    const focus = vi.spyOn(HTMLElement.prototype, "focus");
    setCode(view, "say hi");
    await waitFor(() => expect(commandLine().tagName).toBe("INPUT"));
    const field = commandLine() as HTMLInputElement;
    expect(field.value).toBe("say hi");
    expect(document.activeElement).toBe(field);
    expect(field.selectionStart).toBe("say hi".length);
    // Focus handback always uses `preventScroll: true` since the input is fixed at the bottom.
    const onTheField = focus.mock.calls.filter((_, i) => focus.mock.contexts[i] === field);
    expect(onTheField.length).toBeGreaterThan(0);
    for (const call of onTheField) expect(call).toEqual([{ preventScroll: true }]);
    await userEvent.type(field, "{Home};");
    expect((await evalView()).state.doc.toString()).toBe(";say hi");
  });

  // `viewport.ts` recognizes the plain input via `data-command-line` for scroll-free touch focus;
  // CodeMirror handles its own touch interactions, so it omits the marker.
  it("marks the plain field as the command line for viewport.ts, and not the code editor", async () => {
    await connectedConsole();
    expect(isCommandLine(commandLine())).toBe(true);
    await userEvent.type(commandLine(), ";");
    await evalView();
    expect(isCommandLine(commandLine())).toBe(false);
    expect(document.querySelector("[data-command-line]")).toBeNull();
    await userEvent.keyboard("{Backspace}");
    await waitFor(() => expect(commandLine().tagName).toBe("INPUT"));
    expect(isCommandLine(commandLine())).toBe(true);
  });

  it("keeps the command line's keys: Up and Down through the history, Escape to clear", async () => {
    const { server } = await connectedConsole();
    await userEvent.type(commandLine(), ";1 + 2{Enter}");
    await waitFor(() => expect(server.socket.sent).toHaveLength(1));
    await userEvent.type(commandLine(), "look{Enter}");
    await userEvent.type(commandLine(), ";me");
    expect((await evalView()).state.doc.toString()).toBe(";me");

    await userEvent.keyboard("{ArrowUp}"); // Recalls "look" in the plain input.
    await waitFor(() => expect(commandLine()).toHaveProperty("value", "look"));
    await userEvent.keyboard("{ArrowUp}"); // Recalls ";1 + 2" back in eval mode.
    expect((await evalView()).state.doc.toString()).toBe(";1 + 2");
    await userEvent.keyboard("{ArrowDown}{ArrowDown}"); // Returns to the unsent ";me" draft.
    await waitFor(async () => expect((await evalView()).state.doc.toString()).toBe(";me"));
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(commandLine()).toHaveProperty("value", ""));
    expect(server.socket.sent.map((m) => (m as { line: string }).line)).toEqual([";1 + 2", "look"]);
  });

  it("completes the builtins a ; line may use, and player, me and here, as they are typed", async () => {
    const { server } = await connectedConsole();
    await userEvent.type(commandLine(), ";");
    const view = await evalView();
    await waitFor(() => expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(0));
    await userEvent.keyboard("ask");
    await waitFor(() => expect(currentCompletions(view.state).map((c) => c.label)).toEqual(["ask"]), {
      timeout: 2000,
    });
    await new Promise((r) => setTimeout(r, 100)); // Wait past CodeMirror's interaction grace period.
    await userEvent.keyboard("{Enter}"); // Accepts the completion without submitting the command.
    expect(view.state.doc.toString()).toBe(";ask");
    expect(server.socket.sent).toEqual([]);
    await userEvent.keyboard("(he");
    await waitFor(() => expect(currentCompletions(view.state).map((c) => c.label)).toContain("here"), {
      timeout: 2000,
    });
  });

  // Builtin completion tooltips display server-provided signatures/docs and link directly into the Guide pane.
  it("shows a builtin's signature and doc, and opens its entry in the reference in the Guide pane", async () => {
    const { server } = await connectedConsole();
    expect(MOCK_BUILTINS.map((b) => b.name)).not.toContain("me");
    await userEvent.type(commandLine(), ";");
    const view = await evalView();
    await waitFor(() => expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(0));
    await userEvent.keyboard("name_");
    await waitFor(() => expect(currentCompletions(view.state).map((c) => c.label)).toEqual(["name_of"]), {
      timeout: 2000,
    });
    expect(currentCompletions(view.state)[0].detail).toBe("(obj: Obj) -> str");
    const list = document.querySelector(".cm-tooltip-autocomplete")!;
    expect(list.querySelector("li")?.textContent).toBe("name_of(obj: Obj) -> str");
    const info = await waitFor(() => {
      const found = list.querySelector<HTMLElement>(".cm-completionInfo");
      expect(found).not.toBeNull();
      return found!;
    });
    expect(info.querySelector("code")?.textContent).toBe("name_of(obj: Obj) -> str");
    expect(info.querySelector("p")?.textContent).toBe(
      "Returns what the object's get_display_name returns, or its name if that verb raises an error or doesn't return a string.",
    );
    const link = within(info).getByRole("link", { name: "See the reference" });
    expect(link.getAttribute("href")).toBe("/guide/reference/builtins#name_of");

    await userEvent.click(link);
    expect(currentCompletions(view.state)).toEqual([]); // Completion popup closes.
    const panel = await waitFor(() => {
      const found = document.getElementById("panel-guide");
      expect(found).not.toBeNull();
      return found!;
    });
    const builtins = await within(panel).findByRole("article", { name: "Builtins" }, { timeout: 3000 });
    await waitFor(() =>
      expect(document.activeElement).toBe(within(builtins).getByRole("heading", { level: 2, name: "name_of" })),
    );
    expect(screen.getByRole("tab", { name: "Guide" }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("button", { name: "Build" }).getAttribute("aria-pressed")).toBe("true");
    expect(sent(server, "GET", "/guide/reference/builtins").length).toBeGreaterThan(0);
  });

  it("completes me, here and player on a ; line from a server that lists them, or one that does not", async () => {
    const at = (names: readonly unknown[], typed: string) => {
      const complete = builtinCompletions(() => builtinsOf(names));
      const state = EditorState.create({ doc: typed, extensions: [python()] });
      const result = complete(new CompletionContext(state, typed.length, false));
      return result ? result.options.map((o) => [o.label, o.type, o.detail ?? null]) : null;
    };
    expect(at(MOCK_BUILTINS, ";he")).toEqual([["here", "variable", null]]);
    // Legacy servers returning bare string names still deduplicate `me`, `here`, and `player`.
    expect(at(["ask", "me", "here", "player"], ";")).toBeNull();
    expect(at(["ask", "me", "here", "player"], ";m")).toEqual([["me", "variable", null]]);
    expect(at(["ask", "me", "here", "player"], ";as")).toEqual([
      ["as", "keyword", null],
      ["assert", "keyword", null],
      ["ask", "function", null],
    ]);
  });

  it("offers the names it was given, but not after a dot, nor in a string or a comment", () => {
    const complete = builtinCompletions(() => MOCK_BUILTINS);
    const at = (doc: string, explicit = false) => {
      const state = EditorState.create({ doc, extensions: [python()] });
      const result = complete(new CompletionContext(state, doc.length, explicit));
      return result ? result.options.map((o) => [o.label, o.type]) : null;
    };
    // Case-insensitive prefix matches ordered by Python keywords/constants, variables, functions, then exceptions.
    expect(at(";pl")).toEqual([
      ["player", "variable"],
      ["players", "function"],
    ]);
    expect(at(";a")).toEqual([
      ["and", "keyword"],
      ["as", "keyword"],
      ["assert", "keyword"],
      ["ask", "function"],
    ]);
    expect(at(";pe")).toEqual([["PermissionError", "class"]]);
    expect(at(";Perm")).toEqual([["PermissionError", "class"]]);
    // Exact prefix matching excludes fuzzy subsequence matches on exception names.
    expect(at(";None")).toEqual([["None", "constant"]]);
    expect(at(";no")).toEqual([
      ["None", "constant"],
      ["nonlocal", "keyword"],
      ["not", "keyword"],
      ["notify", "function"],
    ]);
    expect(at(";N")![0]).toEqual(["None", "constant"]);
    // Explicit completions exclude exceptions unless following `except` or `raise`.
    expect(at(";x + ", true)!.map(([label]) => label)).not.toContain("PermissionError");
    expect(at(";raise ", true)!.slice(0, 2)).toEqual([
      ["PermissionError", "class"],
      ["Failure", "class"],
    ]);
    expect(at(";raise P")![0]).toEqual(["PermissionError", "class"]);
    expect(at("; me.na")).toBeNull();
    expect(at(";'pl")).toBeNull();
    expect(at(";x # pl")).toBeNull();
    expect(at(";x + ")).toBeNull(); // Empty prefix only completes when explicitly requested (Ctrl+Space).
    expect(at(";x + ", true)).not.toBeNull();
  });

  it("shows an error in code as the server sends it: a syntax error, or a traceback with no verb to open", async () => {
    const { log } = await connectedConsole();
    await userEvent.type(commandLine(), ";nothing_here");
    await evalView();
    await userEvent.keyboard("{Enter}");
    const report = await within(log).findByText(/NameError: name 'nothing_here' is not defined$/);
    expect(report.textContent).toBe(
      "Traceback (most recent call last):\n" +
        '  File "<eval>", line 1, in eval\n' +
        "NameError: name 'nothing_here' is not defined",
    );
    expect(report.closest("div")!.querySelector("button")).toBeNull(); // Eval tracebacks have no source link button.
    await userEvent.type(commandLine(), ";(1");
    await evalView();
    await userEvent.keyboard("{Enter}");
    expect(await within(log).findByText("SyntaxError: '(' was never closed")).toBeDefined();
    await userEvent.type(commandLine(), ";here.name");
    await evalView();
    await userEvent.keyboard("{Enter}");
    const value = await within(log).findByText((_, el) => el?.tagName === "PRE" && /^=> /.test(el.textContent ?? ""));
    expect(value.textContent).toBe("=> 'The First Room'");
  });

  it("shows what the server says of a line that is all comment, #115, and what to write instead", async () => {
    const { log } = await connectedConsole();
    await userEvent.type(commandLine(), ";");
    const view = await evalView();
    setCode(view, ";#115.wander()");
    await userEvent.keyboard("{Enter}");
    const told = "#115 starts a comment in Python, so the line did nothing. Write Obj(115) instead.";
    expect(commentOnly(115)).toBe(told);
    expect(await within(log).findByText(told)).toBeDefined();
    expect(within(log).queryByText("=> None")).toBeNull();
  });

  it("leaves the line plain for a player who is no programmer, and shows the server's refusal", async () => {
    const { log } = await connectedConsole((s) => s.grant(ALICE)); // Revoke all grants (non-programmer).
    await userEvent.type(commandLine(), ";1 + 2");
    expect(commandLine().tagName).toBe("INPUT");
    expect(screen.queryByTestId("eval-line")).toBeNull();
    await userEvent.keyboard("{Enter}");
    expect(await within(log).findByText(NOT_PROGRAMMER)).toBeDefined();
    expect(within(log).getByText("› ;1 + 2").className).toMatch(/echo/);
    expect(within(log).getByText("› ;1 + 2").querySelector("code")).toBeNull();
  });

  it("leaves the line plain while a question waits: the answer reaches no parser", async () => {
    const { server } = await connectedConsole();
    server.socket.emit({ type: "prompt", text: "Say anything.", task: "t1", from: null, owner: null });
    await screen.findByRole("region", { name: "Question" });
    await userEvent.type(commandLine(), ";1 + 2");
    expect(commandLine().tagName).toBe("INPUT");
  });
});
