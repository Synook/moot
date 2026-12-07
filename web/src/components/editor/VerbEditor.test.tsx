import { undo } from "@codemirror/commands";
import type { EditorView } from "@codemirror/view";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ALICE, FIRST_ROOM, ROOM, type MockServer } from "../../mock/server";
import {
  codeView,
  cssRule,
  cssRules,
  cursorLine,
  mockServer,
  moduleSelector,
  sent,
  setCode,
  stylesheet,
  stylesheets,
  withoutRoutes,
} from "../../test/helpers";
import { TextEditor } from "./TextEditor";
import scheduleStyles from "./ScheduleControl.module.css";
import { commandsSummary, foundLabel, NOT_YOURS, VerbEditor, type EditorTarget } from "./VerbEditor";
import type { Diagnostic, Verb } from "../../moot";
import styles from "./VerbEditor.module.css";

const target = (t: Omit<EditorTarget, "seq">, seq = 1): EditorTarget => ({ ...t, seq });

describe("foundLabel", () => {
  const at = (severity: Diagnostic["severity"]): Diagnostic => ({ line: 1, col: 1, message: "m", severity });

  it("says what was done, then what the checker found: no problems, or how many of each", () => {
    expect(foundLabel("Saved", [])).toBe("Saved. No problems.");
    expect(foundLabel("Saved", [at("error")])).toBe("Saved, with 1 error.");
    expect(foundLabel("Restored version 2", [at("error"), at("error"), at("warning")])).toBe(
      "Restored version 2, with 2 errors and 1 warning.",
    );
    expect(foundLabel("Checked", [])).toBe("Checked. No problems.");
    expect(foundLabel("Checked", [at("hint")])).toBe("Checked, with 1 note.");
  });
});

describe("VerbEditor", () => {
  it("opens a verb: its source in the editor, its commands one per line", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    const view = await codeView();
    expect(view.state.doc.toString()).toBe(server.obj(ROOM).verbs.look.source);
    expect(screen.getByLabelText(/^Commands/)).toHaveProperty("value", "l*ook\nl*ook [at|in|on] <thing>");
    expect(screen.getByRole("heading", { name: `#${ROOM}.look` })).toBeDefined();
    expect(server.log).toContain(`GET /api/objects/${ROOM}/verbs/look`);
  });

  it("opens at the line asked for", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look", line: 4 })} />);
    const view = await codeView();
    await waitFor(() => expect(cursorLine(view)).toBe(4));
    expect(view.hasFocus).toBe(true);
  });

  it("saves the source and the commands, and says so", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const onSaved = vi.fn();
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} onSaved={onSaved} />);
    const view = await codeView();
    const source = "def look():\n    player.tell(this.name)\n";
    setCode(view, source);
    const commands = screen.getByLabelText(/^Commands/);
    await userEvent.clear(commands);
    await userEvent.type(commands, "look{Enter}  l  {Enter}{Enter}");
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    expect(await screen.findByText("Saved. No problems.")).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`).map((r) => r.body)).toEqual([
      { source, commands: ["look", "l"] },
    ]);
    expect(onSaved).toHaveBeenCalledWith(ROOM);
    // History now includes the newly saved version.
    const history = screen.getByRole("combobox", { name: /^History of/ });
    expect(within(history).getAllByRole("option")).toHaveLength(4);
  });

  it("saves with Ctrl+Enter, in the editor and in the commands field", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    const view = await codeView();
    view.focus();
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await screen.findByText("Saved. No problems.");
    await userEvent.click(screen.getByLabelText(/^Commands/));
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`)).toHaveLength(2));
  });

  it("shows diagnostics in the gutter and in a list, errors apart from warnings", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    const view = await codeView();
    setCode(view, 'def look():\n    print("hi")\n    notfy(player, "x")\n');
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    expect(await screen.findByText("Saved, with 1 error and 1 warning.")).toBeDefined();
    const list = screen.getByRole("list", { name: /^Diagnostics of/ });
    const items = within(list).getAllByRole("listitem");
    // Accessible text includes separator words so screen readers and clipboard copies read naturally.
    expect(items.map((li) => [li.dataset.severity, li.textContent])).toEqual([
      ["error", "Error, line 3, column 5: Name `notfy` used when not defined (unresolved-reference)"],
      ["warning", "Warning, line 2, column 5: print() writes nowhere a player sees. Use player.tell(). (print)"],
    ]);
    expect(within(list).getAllByRole("button").map((b) => b.textContent)).toEqual(items.map((li) => li.textContent));
    expect(
      within(list).getByRole("button", {
        name: "Error, line 3, column 5: Name `notfy` used when not defined (unresolved-reference)",
      }),
    ).toBe(within(items[0]).getByRole("button"));
    // Visual spans render severity, CSS data-where position, message, and code separately.
    const row = within(items[0]).getByRole("button");
    const shown = [...row.children].filter((c) => !c.classList.contains("visually-hidden"));
    expect(shown.map((c) => [c.className, c.textContent, c.getAttribute("data-where")])).toEqual([
      [styles.severity, "Error", null],
      [styles.where, "", "3:5"],
      [styles.message, "Name `notfy` used when not defined", null],
      [styles.codeName, "unresolved-reference", null],
    ]);
    expect(row.querySelector(`.${styles.where}`)!.getAttribute("aria-hidden")).toBe("true");
    expect(cssRule(await stylesheet("VerbEditor.module.css"), ".where::before")).toMatchObject({
      content: "attr(data-where)",
    });
    await waitFor(() => {
      expect(view.dom.querySelectorAll(".cm-lint-marker-error")).toHaveLength(1);
      expect(view.dom.querySelectorAll(".cm-lint-marker-warning")).toHaveLength(1);
      expect(view.dom.querySelector(".cm-lintRange-error")?.textContent).toBe("notfy");
    });
    // Clicking a diagnostic moves the cursor to its line.
    await userEvent.click(within(items[0]).getByRole("button"));
    expect(cursorLine(view)).toBe(3);
  });

  it("says when the server would not save", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    setCode(await codeView(), "def look()\n    pass\n");
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    expect(await screen.findByText("Not saved: 1 error.")).toBeDefined();
    expect(screen.getByText("Expected `:` after the parameters")).toBeDefined();
  });

  it("checks without saving", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    const source = "def look():\n    prnt(1)\n";
    setCode(await codeView(), source);
    await userEvent.click(screen.getByRole("button", { name: /^Check #/ }));
    expect(await screen.findByText("Checked, with 1 error.")).toBeDefined();
    const commands = ["l*ook", "l*ook [at|in|on] <thing>"]; // includes current command patterns in the check payload
    expect(sent(server, "POST", "/api/check").map((r) => r.body)).toEqual([{ object: ROOM, verb: "look", source, commands }]);
    expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`)).toHaveLength(0);
  });

  it("says in its status what the checker found, as the marks show it, saved, restored or checked", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    server.obj(ROOM).verbs.look.history[0].source = 'def look():\n    print("hi")\n';
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    const view = await codeView();
    await userEvent.click(screen.getByRole("button", { name: /^Check #/ }));
    expect(await screen.findByText("Checked. No problems.")).toBeDefined();

    setCode(view, "def look():\n    prnt(1)\n");
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    // Status uses role="status" so screen readers announce check results after saving.
    expect((await screen.findByText("Saved, with 1 error.")).getAttribute("role")).toBe("status");
    await waitFor(() => expect(view.dom.querySelectorAll(".cm-lint-marker-error")).toHaveLength(1));

    setCode(view, "def look():\n    pass\n");
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    expect((await screen.findByText("Saved. No problems.")).getAttribute("role")).toBe("status");

    await userEvent.selectOptions(screen.getByRole("combobox", { name: /^History of/ }), "1");
    await userEvent.click(await screen.findByRole("button", { name: /^Restore by saving/ }));
    expect(await screen.findByText("Restored version 1, with 1 warning.")).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`)).toHaveLength(3);
  });

  it("shows an old version read-only, and restores it by saving", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    await codeView();
    const old = server.obj(ROOM).verbs.look.history[0].source;
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /^History of/ }), "1");
    const oldView = await codeView("Version 1 of #3.look");
    expect(oldView.state.doc.toString()).toBe(old);
    expect(oldView.state.readOnly).toBe(true);
    expect(server.log).toContain(`GET /api/objects/${ROOM}/verbs/look/history/1`);
    expect(screen.getByRole("button", { name: /^Save verb/ })).toHaveProperty("disabled", true);

    await userEvent.click(screen.getByRole("button", { name: /^Restore by saving/ }));
    expect(await screen.findByText("Restored version 1. No problems.")).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`)[0].body).toMatchObject({ source: old });
    const view = await codeView();
    expect(view.state.doc.toString()).toBe(old);
    expect(view.state.readOnly).toBe(false);
  });

  it("goes back to the draft from an old version, keeping it", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    const view = await codeView();
    setCode(view, "def look():\n    pass  # a draft\n");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /^History of/ }), "1");
    await codeView("Version 1 of #3.look");
    await userEvent.click(screen.getByRole("button", { name: /^Back to the current version/ }));
    expect((await codeView()).state.doc.toString()).toBe("def look():\n    pass  # a draft\n");
  });

  it("is read-only for a verb the player may not change, whose Save and Ctrl+Enter say so", async () => {
    const server = mockServer({ loggedIn: "alice" });
    expect(NOT_YOURS).toBe("This verb isn't yours to change.");
    // Save button uses aria-disabled (clickable), plus Ctrl+Enter in both code and commands.
    const ways: Record<string, (view: EditorView) => Promise<void>> = {
      Save: () => userEvent.click(screen.getByRole("button", { name: /^Save verb/ })),
      "Ctrl+Enter in the code": async (view) => {
        await userEvent.click(view.contentDOM);
        await userEvent.keyboard("{Control>}{Enter}{/Control}");
      },
      "Ctrl+Enter in the commands": async () => {
        await userEvent.click(screen.getByLabelText(/^Commands/));
        await userEvent.keyboard("{Control>}{Enter}{/Control}");
      },
    };
    for (const [way, press] of Object.entries(ways)) {
      const { unmount } = render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
      const view = await codeView();
      const doc = view.state.doc.toString();
      expect(view.state.readOnly).toBe(true);
      expect(screen.getByText("read-only")).toBeDefined();
      const save = screen.getByRole<HTMLButtonElement>("button", { name: /^Save verb/ });
      expect([save.getAttribute("aria-disabled"), save.disabled, save.title]).toEqual(["true", false, NOT_YOURS]);
      expect(screen.queryByText(NOT_YOURS)).toBeNull();
      await press(view);
      expect((await screen.findByText(NOT_YOURS)).getAttribute("role"), way).toBe("status");
      expect(view.state.doc.toString()).toBe(doc);
      unmount();
    }
    expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`)).toEqual([]);
    // Styled identically to a natively disabled button.
    const looks = cssRules((await stylesheets())["styles/global.css"]).find((r) =>
      r.selector.split(",\n").includes('.button[aria-disabled="true"]'),
    );
    expect(looks?.selector).toContain(".button:disabled");
  });

  // CodeMirror virtualizes off-screen lines, so read-only editors mirror the full source in a
  // visually hidden <pre> referenced by aria-details.
  it("gives assistive technology every line of a read-only verb, beside the editor and hidden from sight", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const long = ["def look():", ...Array.from({ length: 300 }, (_, i) => `    x = ${i}  # line ${i + 2}`)];
    server.obj(ROOM).verbs.look.source = `${long.join("\n")}\n`;
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    const view = await codeView();
    expect(view.state.readOnly).toBe(true);
    const copy = screen.getByRole("region", { name: `Source of #${ROOM}.look in full` });
    expect(copy.querySelector("pre")!.textContent).toBe(server.obj(ROOM).verbs.look.source);
    expect(copy.textContent).toContain("    x = 299  # line 301");
    expect(copy.className).toBe("visually-hidden");
    expect(copy.querySelector("a, button, input, select, textarea, [tabindex], [contenteditable]")).toBeNull();
    expect(view.contentDOM.getAttribute("aria-details")).toBe(copy.id);
    // Visually hidden off-screen while preserving line breaks via <pre>.
    const hidden = cssRule((await stylesheets())["styles/global.css"], ".visually-hidden");
    expect(hidden).toMatchObject({ position: "absolute", width: "1px", height: "1px", "clip-path": "inset(50%)" });
    expect(copy.firstElementChild!.tagName).toBe("PRE");
  });

  it("gives none for a verb the player may change, and one for an old version, which is read-only", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    const view = await codeView();
    expect(view.state.readOnly).toBe(false);
    expect(screen.queryByRole("region", { name: /in full$/ })).toBeNull();
    expect(view.contentDOM.hasAttribute("aria-details")).toBe(false);

    await userEvent.selectOptions(screen.getByRole("combobox", { name: /^History of/ }), "1");
    const oldView = await codeView(`Version 1 of #${ROOM}.look`);
    const copy = screen.getByRole("region", { name: `Version 1 of #${ROOM}.look in full` });
    expect(copy.textContent).toBe(server.obj(ROOM).verbs.look.history[0].source);
    expect(oldView.contentDOM.getAttribute("aria-details")).toBe(copy.id);
  });

  it("says a verb that is not the player's is not theirs as Restore by saving is pressed", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    await codeView();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /^History of/ }), "1");
    await codeView("Version 1 of #3.look");
    const restore = screen.getByRole("button", { name: /^Restore by saving/ });
    expect(restore.getAttribute("aria-disabled")).toBe("true");
    await userEvent.click(restore);
    expect(await screen.findByText(NOT_YOURS)).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`)).toEqual([]);
  });

  it("starts a new verb from a template, unsaved until it is saved", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const states: boolean[] = [];
    render(
      <VerbEditor
        target={target({ object: ALICE, verb: "wave", isNew: true })}
        onStateChange={(s) => states.push(s.dirty)}
      />,
    );
    const view = await codeView();
    expect(view.state.doc.toString()).toBe("def wave():\n    pass\n");
    expect(states.at(-1)).toBe(true);
    expect(server.log).not.toContain(`GET /api/objects/${ALICE}/verbs/wave`);
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    await screen.findByText("Saved. No problems.");
    expect(states.at(-1)).toBe(false);
    expect(server.obj(ALICE).verbs.wave.source).toBe("def wave():\n    pass\n");
  });

  it("goes to another line of the verb already open without loading it again", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const { rerender } = render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" })} />);
    const view = await codeView();
    setCode(view, view.state.doc.toString() + "# edited\n");
    const loads = sent(server, "GET", `/api/objects/${FIRST_ROOM}/verbs/fumble`).length;
    rerender(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble", line: 4 }, 2)} />);
    await waitFor(() => expect(cursorLine(view)).toBe(4));
    expect(view.state.doc.toString()).toContain("# edited");
    expect(sent(server, "GET", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(loads);
  });
});

describe("VerbEditor, the verb's perms", () => {
  const meta = () => screen.getByText(/^Owner /);

  it("shows them in its header, and changes them with PATCH, apart from the source, for the owner", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const onSaved = vi.fn();
    const versions = server.obj(FIRST_ROOM).verbs.fumble.history.length;
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" })} onSaved={onSaved} />);
    const view = await codeView();
    setCode(view, view.state.doc.toString() + "# a draft\n");
    expect(meta().textContent).toBe("Owner Merlin (#2), perms rx");
    const label = `#${FIRST_ROOM}.fumble`;
    await userEvent.click(screen.getByRole("button", { name: `Change perms of ${label}` }));
    const editor = screen.getByRole("group", { name: `Perms of ${label}` });
    expect(within(editor).getByRole("checkbox", { name: /^r / })).toHaveProperty("checked", true);
    expect(within(editor).getByRole("checkbox", { name: /^x / })).toHaveProperty("checked", true);
    await userEvent.click(within(editor).getByRole("checkbox", { name: /^r / }));
    await userEvent.click(within(editor).getByRole("button", { name: "Save perms" }));

    await waitFor(() => expect(screen.queryByRole("group", { name: `Perms of ${label}` })).toBeNull());
    expect(meta().textContent).toBe("Owner Merlin (#2), perms x");
    expect(sent(server, "PATCH", `/api/objects/${FIRST_ROOM}/verbs/fumble`).map((r) => r.body)).toEqual([
      { perms: "x" },
    ]);
    expect(sent(server, "PUT", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(0);
    expect(server.obj(FIRST_ROOM).verbs.fumble.perms).toBe("x");
    expect(server.obj(FIRST_ROOM).verbs.fumble.history).toHaveLength(versions); // permissions update does not add a version entry
    expect(onSaved).toHaveBeenCalledWith(FIRST_ROOM); // notifies parent to refresh the object view
    // Unsaved source draft remains intact.
    expect(view.state.doc.toString()).toContain("# a draft");
    expect(screen.getByTitle("Not saved")).toBeDefined();
  });

  it("says why they were not changed, and keeps the editor open", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" })} />);
    await codeView();
    server.obj(FIRST_ROOM).verbs.fumble.owner = ALICE; // revoke Merlin's ownership and wizard status so PATCH fails
    server.obj(2).wizard = false;
    const label = `#${FIRST_ROOM}.fumble`;
    await userEvent.click(screen.getByRole("button", { name: `Change perms of ${label}` }));
    const editor = screen.getByRole("group", { name: `Perms of ${label}` });
    await userEvent.click(within(editor).getByRole("checkbox", { name: /^x / }));
    await userEvent.click(within(editor).getByRole("button", { name: "Save perms" }));
    expect((await within(editor).findByRole("alert")).textContent).toBe(
      "Not saved: You can't change the perms of that verb.",
    );
    expect(meta().textContent).toBe("Owner Merlin (#2), perms rx");
  });

  it("shows them as letters alone to whoever may not change them", async () => {
    mockServer({ loggedIn: "alice" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    await codeView();
    expect(meta().textContent).toBe("Owner Merlin (#2), perms rxread-only");
    expect(screen.queryByRole("button", { name: /^Change perms of/ })).toBeNull();
  });

  it("saves the verb as the server has it, with them, where the server has no PATCH", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    withoutRoutes(server, /\/verbs\/fumble$/, "PATCH");
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" })} />);
    const view = await codeView();
    setCode(view, "def fumble():\n    pass  # a draft\n");
    const saved = server.obj(FIRST_ROOM).verbs.fumble.source;
    const label = `#${FIRST_ROOM}.fumble`;
    await userEvent.click(screen.getByRole("button", { name: `Change perms of ${label}` }));
    const editor = screen.getByRole("group", { name: `Perms of ${label}` });
    await userEvent.click(within(editor).getByRole("checkbox", { name: /^r / }));
    await userEvent.click(within(editor).getByRole("button", { name: "Save perms" }));
    await waitFor(() => expect(meta().textContent).toBe("Owner Merlin (#2), perms x"));
    // Fallback PUT sends the last saved server source rather than the unsaved draft.
    expect(sent(server, "PUT", `/api/objects/${FIRST_ROOM}/verbs/fumble`).map((r) => r.body)).toEqual([
      { source: saved, commands: ["fumble"], perms: "x" },
    ]);
    expect(view.state.doc.toString()).toContain("# a draft");
  });
});

// Tests for VerbEditor's Delete action inside the header overflow menu: confirmation,
// permissions (`deletable`), and exclusion for inherited, unsaved, or non-owned verbs.
describe("VerbEditor, Delete", () => {
  /** Opens the header overflow menu and returns its group element. */
  async function menu(label: string) {
    await userEvent.click(screen.getByRole("button", { name: /^More for #/ }));
    return screen.getByRole("group", { name: `More for ${label}` });
  }

  it("deletes the verb once the player says so, and tells the workspace", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const onDeleted = vi.fn();
    const label = `#${FIRST_ROOM}.fumble`;
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" })} onDeleted={onDeleted} onClose={vi.fn()} />);
    await codeView();
    const header = document.querySelector("header")!;
    const more = within(header).getByRole("button", { name: /^More for #/ });
    expect([more.querySelector("svg")?.dataset.icon, more.title]).toEqual(["more", `More for ${label}: Delete`]);
    expect(more.parentElement!.nextElementSibling).toBe(within(header).getByRole("button", { name: "Close" })); // positioned before Close
    // Canceling confirmation closes the menu without sending DELETE.
    await userEvent.click(within(await menu(label)).getByRole("button", { name: "Delete" }));
    expect(confirm).toHaveBeenCalledWith(`Delete ${label}? You can't undo this.`);
    expect(screen.queryByRole("group", { name: `More for ${label}` })).toBeNull();
    expect(sent(server, "DELETE", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toEqual([]);
    expect(onDeleted).not.toHaveBeenCalled();
    // Confirming sends DELETE and notifies the workspace.
    confirm.mockReturnValue(true);
    await userEvent.click(within(await menu(label)).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(onDeleted).toHaveBeenCalledWith(FIRST_ROOM));
    expect(sent(server, "DELETE", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(1);
    expect(server.obj(FIRST_ROOM).verbs.fumble).toBeUndefined();
  });

  it("closes its menu with Escape, keeping the focus there, rather than going to the console", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" })} onDeleted={vi.fn()} />);
    await codeView();
    await menu(`#${FIRST_ROOM}.fumble`);
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("group", { name: `More for #${FIRST_ROOM}.fumble` })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^More for #/ }));
  });

  it("says why the verb was not deleted, and keeps it open", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onDeleted = vi.fn();
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" })} onDeleted={onDeleted} />);
    await codeView();
    // Revoke Merlin's ownership and wizard status so DELETE is rejected.
    server.obj(FIRST_ROOM).verbs.fumble.owner = ALICE;
    server.obj(FIRST_ROOM).owner = ALICE;
    server.obj(2).wizard = false;
    await userEvent.click(within(await menu(`#${FIRST_ROOM}.fumble`)).getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("Not deleted: You can't delete that verb.")).toBeDefined();
    expect(onDeleted).not.toHaveBeenCalled();
    expect(server.obj(FIRST_ROOM).verbs.fumble).toBeDefined();
    expect(await codeView()).toBeDefined();
  });

  it("offers it for a read-only verb on an object the player owns, as in LambdaMOO, and deletes it", async () => {
    // Alice owns the room while Merlin owns the verb: read-only for Alice, but still deletable.
    const server = mockServer({ loggedIn: "alice" });
    server.obj(FIRST_ROOM).owner = ALICE;
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onDeleted = vi.fn();
    const label = `#${FIRST_ROOM}.fumble`;
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" })} onDeleted={onDeleted} />);
    const view = await codeView();
    expect(view.state.readOnly).toBe(true);
    expect(screen.getByText("read-only")).toBeDefined();
    expect(screen.getByRole("button", { name: /^More for #/ }).title).toBe(`More for ${label}: Delete`);
    await userEvent.click(within(await menu(label)).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(onDeleted).toHaveBeenCalledWith(FIRST_ROOM));
    expect(sent(server, "DELETE", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(1);
    expect(server.obj(FIRST_ROOM).verbs.fumble).toBeUndefined();
  });

  it("offers it for a verb the player may change, from an older server that says nothing of deletable", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
      const [status, reply] = handle(method, url, body);
      if (method !== "GET" || status !== 200 || !url.pathname.includes("/verbs/")) return [status, reply];
      const older: Partial<Verb> = { ...(reply as Verb) };
      delete older.deletable;
      return [status, older];
    });
    // Older server omits `deletable`: read-only verb hides Delete.
    server.obj(FIRST_ROOM).owner = ALICE;
    const theirs = render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" })} onDeleted={vi.fn()} />);
    await codeView();
    expect(screen.getByText("read-only")).toBeDefined();
    expect(screen.queryByRole("button", { name: /^More for #/ })).toBeNull();
    theirs.unmount();
    // Editable verb owned by Alice still shows Delete.
    server.obj(FIRST_ROOM).verbs.fumble.owner = ALICE;
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" })} onDeleted={vi.fn()} />);
    await codeView();
    expect(screen.getByRole("button", { name: /^More for #/ })).toBeDefined();
  });

  it("offers none for a verb whose object is not the player's either, one inherited, a new verb, or a text", async () => {
    // Alice cannot edit or delete Merlin's verb on Merlin's room.
    mockServer({ loggedIn: "alice" });
    const { unmount } = render(<VerbEditor target={target({ object: ROOM, verb: "look" })} onDeleted={vi.fn()} />);
    await codeView();
    expect(screen.queryByRole("button", { name: /^More for #/ })).toBeNull();
    unmount();
    // Inherited verb opens on its defining object (ROOM), so Delete is omitted.
    const server = mockServer({ loggedIn: "merlin" });
    const inherited = render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "look" })} onDeleted={vi.fn()} />);
    expect(await screen.findByRole("heading", { name: `#${ROOM}.look` })).toBeDefined();
    expect(sent(server, "GET", `/api/objects/${FIRST_ROOM}/verbs/look`)).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /^More for #/ })).toBeNull();
    inherited.unmount();
    // Unsaved new verbs and editors without `onDeleted` omit Delete.
    const fresh = render(<VerbEditor target={target({ object: ALICE, verb: "wave", isNew: true })} onDeleted={vi.fn()} />);
    await codeView();
    expect(screen.queryByRole("button", { name: /^More for #/ })).toBeNull();
    fresh.unmount();
    const standalone = render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" })} />);
    await codeView();
    expect(screen.queryByRole("button", { name: /^More for #/ })).toBeNull();
    standalone.unmount();
    // Text properties have no Delete menu (properties are deleted in Objects).
    render(<TextEditor target={{ object: ALICE, prop: "description", seq: 1 }} onClose={vi.fn()} />);
    await codeView(/^Text of/);
    expect(screen.queryByRole("button", { name: /^More for #/ })).toBeNull();
  });
});

// Tests for VerbEditor's "Copy from" action: replacing an override with its readable parent verb source as an undoable edit.
describe("VerbEditor, Copy from", () => {
  /** Creates an override of `look` on FIRST_ROOM that calls `inherited()`. */
  function overridden(server: MockServer) {
    const [status] = server.handle("POST", new URL(`http://mock/api/objects/${FIRST_ROOM}/verbs/look/override`), {});
    expect(status).toBe(200);
    return server.obj(FIRST_ROOM).verbs.look.source;
  }

  async function copyFrom() {
    await userEvent.click(screen.getByRole("button", { name: /^More for #/ }));
    await userEvent.click(screen.getByRole("button", { name: "Copy from Generic Room" }));
  }

  it("is offered only for a verb that overrides one the player may read", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    // Non-overriding verb omits "Copy from" (and the overflow menu without Delete).
    const { unmount } = render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    await codeView();
    expect(screen.queryByRole("button", { name: /^More for #/ })).toBeNull();
    unmount();
    // Overriding verb offers "Copy from" alongside Delete.
    overridden(server);
    const again = render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "look" })} onDeleted={vi.fn()} />);
    await codeView();
    const more = screen.getByRole("button", { name: /^More for #/ });
    expect(more.title).toBe(`More for #${FIRST_ROOM}.look: Copy from Generic Room, Delete`);
    await userEvent.click(more);
    const item = screen.getByRole("button", { name: "Copy from Generic Room" });
    expect([item.className, item.title]).toEqual(["menu-item", "Replace this code with the code of the verb it overrides"]);
    again.unmount();
    // Unreadable parent verb hides "Copy from" even when the override is editable.
    server.obj(ROOM).verbs.look.perms = "x";
    server.obj(ROOM).verbs.look.owner = ALICE;
    server.obj(2).wizard = false;
    server.grant(2);
    const hidden = render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "look" })} />);
    const view = await codeView();
    expect(view.state.readOnly).toBe(false);
    expect(screen.queryByRole("button", { name: /^More for #/ })).toBeNull();
    hidden.unmount();
  });

  it("replaces the untouched override with the code it overrides without asking, and saves nothing", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const stub = overridden(server);
    const confirm = vi.spyOn(window, "confirm");
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "look" })} />);
    const view = await codeView();
    expect(view.state.doc.toString()).toBe(stub);
    await copyFrom();
    await waitFor(() => expect(view.state.doc.toString()).toBe(server.obj(ROOM).verbs.look.source));
    expect(confirm).not.toHaveBeenCalled();
    expect(await screen.findByText("Copied from Generic Room. Save to keep it.")).toBeDefined();
    expect(screen.getByTitle("Not saved")).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${FIRST_ROOM}/verbs/look`)).toEqual([]);
    expect(server.obj(FIRST_ROOM).verbs.look.source).toBe(stub);
    // Undo restores the original override stub.
    undo(view);
    expect(view.state.doc.toString()).toBe(stub);
  });

  it("asks first when the code was changed, and leaves it as it was when told not to", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    overridden(server);
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "look" })} />);
    const view = await codeView();
    const mine = "def look(thing=None):\n    player.tell('Dusty.')\n";
    setCode(view, mine);
    await copyFrom();
    expect(confirm).toHaveBeenCalledWith(
      "Replace your code with Generic Room's look? You can undo this before you save.",
    );
    expect(view.state.doc.toString()).toBe(mine);
    expect(sent(server, "GET", `/api/objects/${ROOM}/verbs/look`)).toEqual([]);
    // Confirming replaces the code without saving, and undo restores the prior edit.
    confirm.mockReturnValue(true);
    await copyFrom();
    await waitFor(() => expect(view.state.doc.toString()).toBe(server.obj(ROOM).verbs.look.source));
    expect(sent(server, "PUT", `/api/objects/${FIRST_ROOM}/verbs/look`)).toEqual([]);
    undo(view);
    expect(view.state.doc.toString()).toBe(mine);
  });

  it("asks first of an override saved since, which is no longer the one the server made", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const stub = overridden(server);
    server.obj(FIRST_ROOM).verbs.look.source = stub.replace("return inherited", "player.tell('Hm.')\n    return inherited");
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "look" })} />);
    await codeView();
    await copyFrom();
    expect(confirm).toHaveBeenCalledTimes(1);
  });
});

// Tests for inherited command patterns on verb overrides: read-only display, toggling Inherit to copy/revert,
// and omitting Inherit when the verb does not override a parent or is read-only.
describe("VerbEditor, inherited commands", () => {
  /** Creates an override of `look` on FIRST_ROOM that inherits Generic Room's commands. */
  function overridden(server: MockServer) {
    const [status] = server.handle("POST", new URL(`http://mock/api/objects/${FIRST_ROOM}/verbs/look/override`), {});
    expect(status).toBe(200);
    return server.obj(FIRST_ROOM).verbs.look.source;
  }

  const LOOKS = "l*ook\nl*ook [at|in|on] <thing>"; // Generic Room's commands
  const inherited = () => screen.getByLabelText<HTMLTextAreaElement>(
      `Commands of #${FIRST_ROOM}.look: inherited from Generic Room's look (#${ROOM})`,
    );
  const own = () => screen.getByLabelText<HTMLTextAreaElement>(/^Commands of #\d+\.\w+ \(one pattern per line/);
  const inherit = () => screen.getByRole("button", { name: /^Inherit/ });

  it("says where a verb's commands come from, and lists them read-only, with Inherit pressed", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    overridden(server);
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "look" })} />);
    await codeView();
    expect(inherited().value).toBe(LOOKS);
    expect(inherited().readOnly).toBe(true);
    expect(inherit().getAttribute("aria-pressed")).toBe("true");
    expect(inherit().title).toBe("Give this verb its own commands, starting from a copy of these");
    // Collapsed toggle row also displays the inheritance label.
    await userEvent.click(screen.getByRole("button", { name: /^Commands/ }));
    expect(screen.getByRole("button", { name: /^Commands/ }).textContent).toBe(
      `Commands of #${FIRST_ROOM}.lookinherited from Generic Room's look (#${ROOM}): l*ook · l*ook [at|in|on] <thing>`,
    );
  });

  it("gives the verb its own from a copy, and takes it back to inheriting, each saved as such", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const source = overridden(server);
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "look" })} />);
    await codeView();
    await userEvent.click(inherit());
    expect(inherit().getAttribute("aria-pressed")).toBe("false");
    expect(inherit().title).toBe(`Inherit the commands of Generic Room's look (#${ROOM}) again, and any change to them`);
    expect(own().value).toBe(LOOKS); // editable copy of inherited commands
    expect(own().readOnly).toBe(false);
    expect(screen.getByTitle("Not saved")).toBeDefined();
    await userEvent.type(own(), "{Enter}glance");
    await userEvent.click(screen.getByRole("button", { name: /^Check #/ }));
    await waitFor(() => expect(sent(server, "POST", "/api/check")).toHaveLength(1));
    const commands = ["l*ook", "l*ook [at|in|on] <thing>", "glance"];
    expect(sent(server, "POST", "/api/check")[0].body).toEqual({ object: FIRST_ROOM, verb: "look", source, commands });
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    expect(await screen.findByText("Saved. No problems.")).toBeDefined();
    expect(server.obj(FIRST_ROOM).verbs.look.commands).toEqual(commands);
    // Re-enabling Inherit reverts to Generic Room's commands and saves `inherits: true`.
    await userEvent.click(inherit());
    expect(inherited().value).toBe(LOOKS);
    await userEvent.click(screen.getByRole("button", { name: /^Check #/ }));
    await waitFor(() => expect(sent(server, "POST", "/api/check")).toHaveLength(2));
    expect(sent(server, "POST", "/api/check")[1].body).toEqual({ object: FIRST_ROOM, verb: "look", source, inherits: true });
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    await waitFor(() => expect(sent(server, "PUT", `/api/objects/${FIRST_ROOM}/verbs/look`)).toHaveLength(2));
    expect(sent(server, "PUT", `/api/objects/${FIRST_ROOM}/verbs/look`).map((r) => r.body)).toEqual([
      { source, commands },
      { source, inherits: true },
    ]);
    expect(server.obj(FIRST_ROOM).verbs.look.commands).toBeNull();
    expect(screen.queryByTitle("Not saved")).toBeNull();
    // Subsequent edits to the parent's commands are reflected on reopen.
    server.obj(ROOM).verbs.look.commands = ["peer"];
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "look" }, 2)} />);
    await waitFor(() => expect(screen.getAllByLabelText(/^Commands of #\d+\.look: inherited/).map((f) => (f as HTMLTextAreaElement).value)).toContain("peer"));
  });

  it("offers no Inherit for a verb that overrides none, nor to a player who may not change it", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const { unmount } = render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    await codeView();
    expect(screen.queryByRole("button", { name: /^Inherit/ })).toBeNull();
    unmount();
    overridden(server);
    server.obj(FIRST_ROOM).verbs.look.owner = ALICE;
    server.obj(2).wizard = false;
    render(<VerbEditor target={target({ object: FIRST_ROOM, verb: "look" })} />);
    await codeView();
    expect(inherited().value).toBe(LOOKS);
    expect(screen.queryByRole("button", { name: /^Inherit/ })).toBeNull();
  });
});

// Tests for collapsing the commands textarea and hiding header/schedule chrome when the on-screen keyboard
// makes the viewport short (`data-keyboard="open"` + `data-short`).
describe("VerbEditor, its commands folded under the keyboard", () => {
  afterEach(() => {
    delete document.documentElement.dataset.keyboard;
    delete document.documentElement.dataset.short;
  });

  /** Sets the `data-keyboard` and `data-short` flags on `<html>` as viewport.ts does. */
  const flags = async (keyboard: boolean, short: boolean) => {
    await act(async () => {
      const root = document.documentElement;
      if (keyboard) root.dataset.keyboard = "open";
      else delete root.dataset.keyboard;
      if (short) root.dataset.short = "";
      else delete root.dataset.short;
    });
  };
  const toggle = () => screen.getByRole("button", { name: /^Commands/ });
  const field = () => screen.getByLabelText<HTMLTextAreaElement>(/^Commands of #\d+\.\w+ \(one pattern per line/);
  /** Asserts `aria-expanded` matches textarea/hint visibility and returns whether commands are expanded. */
  const open = () => {
    const expanded = toggle().getAttribute("aria-expanded");
    const shown = !field().hidden && !document.querySelector<HTMLElement>(`.${styles.commandsHint}`)!.hidden;
    if ((expanded === "true") !== shown) throw new Error(`aria-expanded is ${expanded}, the field shown: ${shown}`);
    return shown;
  };
  // Collapsed toggle text combining the accessible label and command summary.
  const LOOK = `Commands of #${ROOM}.lookl*ook · l*ook [at|in|on] <thing>`;

  it("says what a verb's commands are, folded: each pattern, or none", () => {
    expect(commandsSummary("look\nlook at <thing>")).toBe("look · look at <thing>");
    expect(commandsSummary("  look  \n\n l \n")).toBe("look · l");
    expect(commandsSummary("")).toBe("none");
    expect(commandsSummary("\n  \n")).toBe("none");
  });

  it("opens them while the app has the height, and folds them while the keyboard is up and it is short", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    await codeView();
    expect(open()).toBe(true);
    expect(field().id).not.toBe(""); // unique per-editor textarea ID referenced by aria-controls
    expect(toggle().getAttribute("aria-controls")).toBe(field().id);
    expect(toggle().textContent).toBe(`Commands of #${ROOM}.look`); // hint moves to the textarea label when expanded
    expect(field().value).toBe("l*ook\nl*ook [at|in|on] <thing>");

    await flags(true, false); // keyboard open with tall viewport (e.g. portrait iPad)
    expect(open()).toBe(true);
    await flags(true, true); // keyboard open with short viewport (e.g. phone or landscape tablet)
    expect(open()).toBe(false);
    expect(toggle().textContent).toBe(LOOK);
    await flags(false, true); // keyboard closed
    expect(open()).toBe(true);
  });

  it("names each editor's commands field by its own label, with two editors open, as the workspace's tabs are", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(
      <>
        <VerbEditor target={target({ object: ROOM, verb: "look" })} />
        <VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" })} />
      </>,
    );
    await codeView(`Source of #${ROOM}.look`);
    await codeView(`Source of #${FIRST_ROOM}.fumble`);
    // Each mounted editor gets a distinct ID so its label binds only to its own textarea.
    const fields = screen.getAllByRole<HTMLTextAreaElement>("textbox", {
      name: /^Commands of #\d+\.\w+ \(one pattern per line, such as look at <thing>\)$/,
    });
    expect(fields.map((f) => f.value)).toEqual([
      "l*ook\nl*ook [at|in|on] <thing>",
      server.obj(FIRST_ROOM).verbs.fumble.commands!.join("\n"),
    ]);
    expect(new Set(fields.map((f) => f.id)).size).toBe(2);
    // Each toggle controls only its own textarea.
    const toggles = screen.getAllByRole("button", { name: /^Commands/ });
    expect(toggles.map((t) => t.getAttribute("aria-controls"))).toEqual(fields.map((f) => f.id));
    await userEvent.click(toggles[1]);
    expect([fields[0].hidden, fields[1].hidden]).toEqual([false, true]);
  });

  it("starts folded under both flags, and opens and folds by its row, whatever the flags then", async () => {
    mockServer({ loggedIn: "merlin" });
    await flags(true, true);
    const { rerender } = render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    await codeView();
    expect(open()).toBe(false);
    expect(toggle().textContent).toBe(LOOK);

    await userEvent.click(toggle());
    expect(open()).toBe(true);
    await flags(false, false);
    await flags(true, true);
    expect(open()).toBe(true); // explicit user toggle persists across flag changes
    await userEvent.click(toggle());
    expect(open()).toBe(false);
    await flags(false, false);
    expect(open()).toBe(false); // remains collapsed as explicitly chosen

    // Opening a different verb resets the manual override back to automatic behavior.
    rerender(<VerbEditor target={target({ object: FIRST_ROOM, verb: "fumble" }, 2)} />);
    await screen.findByRole("heading", { name: `#${FIRST_ROOM}.fumble` });
    expect(open()).toBe(true);
    await flags(true, true);
    expect(open()).toBe(false);
    expect(toggle().textContent).toBe(`Commands of #${FIRST_ROOM}.fumblefumble`);
  });

  it("keeps them open as the keyboard comes up while they have the focus, or unsaved changes", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    await codeView();
    const check = screen.getByRole("button", { name: /^Check #/ });
    await userEvent.click(field()); // focusing commands before the keyboard opens keeps it expanded
    await flags(true, true);
    expect(open()).toBe(true);
    await userEvent.type(field(), "{Enter}l");
    act(() => check.focus()); // moving focus away keeps commands expanded while changes are unsaved
    expect(open()).toBe(true);
    expect(screen.getByTitle("Not saved")).toBeDefined();

    // Reverting the edit and blurring lets commands collapse again.
    await userEvent.clear(field());
    await userEvent.type(field(), "l*ook{Enter}l*ook [[at|in|on] <thing>"); // double `[` escapes a literal `[` in userEvent
    act(() => check.focus());
    expect(open()).toBe(false);
    expect(toggle().textContent).toBe(LOOK);
  });

  it("saves the commands it has, folded or open, as it saved them before", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    await flags(true, true);
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    const view = await codeView();
    const source = view.state.doc.toString();
    expect(open()).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    expect(await screen.findByText("Saved. No problems.")).toBeDefined();

    await userEvent.click(toggle());
    await userEvent.clear(field());
    await userEvent.type(field(), "glance{Enter}  l  {Enter}");
    await userEvent.click(toggle()); // collapsing with unsaved changes still updates the summary
    expect(open()).toBe(false);
    expect(toggle().textContent).toBe(`Commands of #${ROOM}.lookglance · l`);
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    await waitFor(() => expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`)).toHaveLength(2));
    expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`).map((r) => r.body)).toEqual([
      { source, commands: ["l*ook", "l*ook [at|in|on] <thing>"] },
      { source, commands: ["glance", "l"] },
    ]);
    // Check sends the current draft commands even while collapsed.
    await userEvent.click(screen.getByRole("button", { name: /^Check #/ }));
    await waitFor(() => expect(sent(server, "POST", "/api/check")).toHaveLength(1));
    const commands = ["glance", "l"];
    expect(sent(server, "POST", "/api/check")[0].body).toEqual({ object: ROOM, verb: "look", source, commands });
  });

  it("has the line of owner and perms picked out under both flags, in either editor's header alone", async () => {
    const rule = ':global(:root[data-keyboard="open"][data-short]) .head > .meta';
    expect(cssRule(await stylesheet("VerbEditor.module.css"), rule)).toEqual({ display: "none" });
    const picked = () => [...document.querySelectorAll(moduleSelector(rule, styles))];
    mockServer({ loggedIn: "alice" });
    const { unmount } = render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    await codeView();
    const meta = screen.getByText(/^Owner /);
    expect(meta.textContent).toBe("Owner Merlin (#2), perms rxread-only");
    for (const [keyboard, short] of [
      [false, false],
      [true, false],
      [false, true],
    ]) {
      await flags(keyboard, short);
      expect(picked()).toEqual([]);
    }
    await flags(true, true);
    expect(picked()).toEqual([meta]); // hides owner/perms metadata without hiding title or commands
    await flags(false, false);
    expect(picked()).toEqual([]);
    unmount();

    // TextEditor hides its header metadata line, not the toolbar line/character count.
    render(<TextEditor target={{ object: ALICE, prop: "description", seq: 1 }} />);
    await codeView(/^Text of/);
    await flags(true, true);
    expect(picked()).toEqual([screen.getByText(/^Text of/)]);
    expect(screen.getByText(/ lines?, \d+ characters$/).classList).toContain(styles.meta);
  });

  it("has the schedule at its foot picked out under both flags, and nothing else of the editor", async () => {
    const rule = ':global(:root[data-keyboard="open"][data-short]) .schedule';
    expect(cssRule(await stylesheet("ScheduleControl.module.css"), rule)).toEqual({ display: "none" });
    const picked = () => [...document.querySelectorAll(moduleSelector(rule, scheduleStyles))];
    mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    await codeView();
    const schedule = await screen.findByRole("region", { name: "Schedule" });
    for (const [keyboard, short] of [
      [false, false],
      [true, false],
      [false, true],
    ]) {
      await flags(keyboard, short);
      expect(picked()).toEqual([]);
    }
    await flags(true, true);
    expect(picked()).toEqual([schedule]); // hides only the schedule section, leaving code and toolbar visible
    expect(schedule.contains(screen.getByRole("button", { name: /^Save verb/ }))).toBe(false);
    await flags(false, false);
    expect(picked()).toEqual([]);
  });
});

// CSS contract tests for short viewports: the editor fills and scrolls inside its pane while reserving
// minimum height for code and commands (layout measurements are covered in E2E).
describe("the editor, in a pane shorter than it", () => {
  it("fills its pane and scrolls in itself, the code giving way to the height, the commands to two lines", async () => {
    const css = await stylesheet("VerbEditor.module.css");
    expect(cssRule(css, ".editor")).toMatchObject({
      display: "flex",
      "flex-direction": "column",
      height: "100%",
      "min-height": "0",
      "overflow-y": "auto",
    });
    expect(cssRule(css, ".code")).toMatchObject({
      flex: "1",
      "min-height": "min(12rem, calc(0.4 * var(--app-height, 100dvh)))",
      overflow: "hidden",
    });
    expect(cssRule(css, ".code :global(.code-editor)").height).toBe("100%"); // CodeMirror scrolls internally inside .code
    // Minimum height for two lines (line-height 1.5) plus vertical padding and border.
    expect(cssRule(css, ".commands")).toMatchObject({ "min-height": "calc(3em + 0.8rem + 2px)", "line-height": "1.5" });
    expect(cssRule(css, ".diagnostics")).toMatchObject({ flex: "none", "max-height": "30%" });
    // Verify no unexpected fixed heights prevent the editor from shrinking inside short panes.
    const heights = cssRules(css).flatMap(({ selector, declarations }) =>
      ["height", "min-height"]
        .filter((p) => declarations[p] !== undefined)
        .map((p) => `${selector} ${p}: ${declarations[p]}`),
    );
    expect(heights).toEqual([
      ".editor height: 100%",
      ".editor min-height: 0",
      ".commandsToggle min-height: var(--control)",
      ".commandsToggle::before height: 0.4rem", // chevron indicator
      ".commands min-height: calc(3em + 0.8rem + 2px)",
      ".code min-height: min(12rem, calc(0.4 * var(--app-height, 100dvh)))",
      ".code :global(.code-editor) height: 100%",
      ".toolbar > :global(.button) min-height: var(--control-lg)",
      ".history select min-height: var(--control-lg)",
    ]);
  });

  it("has each editor's parts in those boxes: the code in its own, the rest in the editor, which scrolls", async () => {
    mockServer({ loggedIn: "merlin" });
    const { unmount } = render(<VerbEditor target={target({ object: ROOM, verb: "look" })} />);
    await codeView();
    const verb = document.querySelector<HTMLElement>(`.${styles.editor}`)!;
    expect(verb.querySelector(`.${styles.code} > [data-testid="code-editor"]`)).not.toBeNull();
    expect(screen.getByLabelText(/^Commands/).classList).toContain(styles.commands);
    expect(verb.contains(screen.getByRole("button", { name: /^Save verb/ }))).toBe(true);
    unmount();

    render(<TextEditor target={{ object: ALICE, prop: "description", seq: 1 }} />);
    await codeView(/^Text of/);
    const text = document.querySelector<HTMLElement>(`.${styles.editor}`)!;
    expect(text.querySelector(`.${styles.code} > [data-testid="code-editor"]`)).not.toBeNull();
    expect(text.contains(screen.getByRole("button", { name: /^Save property/ }))).toBe(true);
  });
});
