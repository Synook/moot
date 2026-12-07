// Tests for the editor Close button: closing open verbs/properties, prompting on unsaved changes, and keeping the pane empty.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { ALICE, MERLIN, PLAYER } from "../../mock/server";
import { codeView, mockServer, searchAndChoose, sent, setCode, startIn, verbNamed } from "../../test/helpers";
import { NOTHING_OPEN } from "./VerbEditor";

/** Renders the app in build mode as `who` and returns the mock server and editor panel accessor. */
async function building(who: "alice" | "merlin") {
  startIn("build");
  const server = mockServer({ loggedIn: who });
  render(<App />);
  await screen.findAllByRole("article");
  return { server, panel: () => document.getElementById("panel-verb")! };
}

/** Opens `verb` in the editor from the object panel matching `name`. */
async function openVerb(name: string | RegExp, verb: string) {
  const article = await screen.findByRole("article", { name });
  const verbs = within(article).getByRole("region", { name: "Verbs" });
  await userEvent.click(within(verbs).getByRole("button", { name: verbNamed(verb) }));
}

/** Returns the Editor pane tab element. */
const paneTab = () => within(screen.getByRole("tablist", { name: "Editor pane" })).getByRole("tab", { name: /^Editor/ });

/** Returns the editor pane column container and its tab. */
const editorPane = () => ({ column: document.getElementById("pane-editor"), tab: paneTab() });

describe("The editor pane's Close", () => {
  it("closes the verb open, with no question while nothing is changed, and the pane stays, empty", async () => {
    const { server, panel } = await building("merlin");
    const confirm = vi.spyOn(window, "confirm");
    expect(within(panel()).getByText(NOTHING_OPEN)).toBeDefined();
    await searchAndChoose("Merlin", `Merlin #${MERLIN}`);
    await openVerb(`Merlin (#${MERLIN})`, "inventory");
    await codeView(`Source of #${PLAYER}.inventory`);
    const close = within(panel()).getByRole("button", { name: "Close" });
    expect(close.querySelector("svg")?.dataset.icon).toBe("close");
    expect(close.title).toBe("Close it and keep the pane");
    expect(close.closest("header")).not.toBeNull();

    await userEvent.click(close);
    expect(confirm).not.toHaveBeenCalled();
    expect(within(panel()).getByText(NOTHING_OPEN)).toBeDefined();
    expect(screen.queryByRole("textbox", { name: /^Source of/ })).toBeNull();
    expect(within(panel()).queryByRole("button", { name: "Close" })).toBeNull();
    // Pane stays visible and selected, and focus returns to the command input.
    expect(editorPane().column?.hidden).toBe(false);
    expect(editorPane().tab.textContent).toBe("Editor");
    expect(editorPane().tab.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Command" }));
    expect(sent(server, "PUT", `/api/objects/${PLAYER}/verbs/inventory`)).toEqual([]);

    // Reopening loads the verb again.
    await openVerb(`Merlin (#${MERLIN})`, "inventory");
    expect(await codeView(`Source of #${PLAYER}.inventory`)).toBeDefined();
  });

  it("asks before it closes a draft with unsaved changes, and keeps it if told not to", async () => {
    const { server, panel } = await building("merlin");
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    await searchAndChoose("Merlin", `Merlin #${MERLIN}`);
    await openVerb(`Merlin (#${MERLIN})`, "inventory");
    const view = await codeView(`Source of #${PLAYER}.inventory`);
    setCode(view, 'def inventory():\n    player.tell("Pockets.")\n');
    await waitFor(() => expect(paneTab().textContent).toBe("Editor ●"));

    await userEvent.click(within(panel()).getByRole("button", { name: "Close" }));
    expect(confirm).toHaveBeenCalledWith(`#${PLAYER}.inventory has unsaved changes. Close it and discard them?`);
    expect(view.state.doc.toString()).toContain("Pockets.");
    expect(paneTab().textContent).toBe("Editor ●");

    confirm.mockReturnValue(true);
    await userEvent.click(within(panel()).getByRole("button", { name: "Close" }));
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(within(panel()).getByText(NOTHING_OPEN)).toBeDefined();
    await waitFor(() => expect(editorPane().tab.textContent).toBe("Editor"));
    expect(sent(server, "PUT", `/api/objects/${PLAYER}/verbs/inventory`)).toEqual([]);
  });

  it("closes a text property open in the editor too", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ALICE).props.story = { value: "Once.\nTwice.", owner: ALICE, perms: "rw", defines: true };
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    const alice = await screen.findByRole("article", { name: `Alice (#${ALICE})` });
    await userEvent.click(within(alice).getByRole("button", { name: "Edit story" }));
    const view = await codeView(`Text of #${ALICE}.story`);
    expect(paneTab().textContent).toBe("Editor");
    setCode(view, "Once upon a time.");
    await waitFor(() => expect(paneTab().textContent).toBe("Editor ●"));
    const panel = document.getElementById("panel-verb")!;
    await userEvent.click(within(panel).getByRole("button", { name: "Close" }));
    expect(confirm).toHaveBeenCalledWith(`#${ALICE}.story has unsaved changes. Close it and discard them?`);
    expect(within(panel).getByText(NOTHING_OPEN)).toBeDefined();
    expect(paneTab().textContent).toBe("Editor");
    expect(paneTab().getAttribute("aria-selected")).toBe("true");
    expect(server.obj(ALICE).props.story.value).toBe("Once.\nTwice.");
  });
});
