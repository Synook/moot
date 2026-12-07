// Tests maximizing the editor pane: expanding to fill the workspace below the header,
// restoring via button/Esc/navigation, and not persisting across reloads.

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { LAYOUT_KEY } from "../../layout";
import { ALICE, FIRST_ROOM, MERLIN, PLAYER } from "../../mock/server";
import { atWidth, codeView, mockServer, searchAndChoose, startIn, verbNamed } from "../../test/helpers";
import { MAXIMIZE_TITLE, RESTORE_TITLE } from "../editor/VerbEditor";

/** Renders the app in build mode as `who` and waits for the Objects pane to load. */
async function building(who: "alice" | "merlin" = "merlin") {
  startIn("build");
  const server = mockServer({ loggedIn: who });
  render(<App />);
  await screen.findAllByRole("article");
  return server;
}

/** Opens `verb` on FIRST_ROOM from the Objects pane and returns its CodeMirror view. */
async function openRoomVerb(verb: string) {
  const room = await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
  await userEvent.click(within(within(room).getByRole("region", { name: "Verbs" })).getByRole("button", { name: verbNamed(verb) }));
  return codeView(`Source of #${FIRST_ROOM}.${verb}`);
}

const panes = () =>
  screen
    .getAllByRole("region")
    .filter((r) => r.tagName === "SECTION" && r.id.startsWith("pane-"))
    .map((r) => r.getAttribute("aria-label"));
const panel = () => document.getElementById("panel-verb")!;
const grid = () => document.querySelector<HTMLElement>("[data-columns]")!;

describe("The editor, maximized", () => {
  it("has Maximize beside Close, which gives it the workspace, and Restore, which gives the panes back", async () => {
    await building();
    await openRoomVerb("fumble");
    const header = panel().querySelector("header")!;
    const maximize = within(header).getByRole("button", { name: "Maximize" });
    expect(maximize.nextElementSibling).toBe(within(header).getByRole("button", { name: "Close" }));
    expect(maximize.title).toBe(MAXIMIZE_TITLE);
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);

    await userEvent.click(maximize);
    expect(panes()).toEqual(["Editor"]); // editor fills the workspace below the header
    expect(screen.queryByRole("tablist", { name: "Editor pane" })).toBeNull(); // pane tabs are hidden while maximized
    expect(grid().style.getPropertyValue("--columns")).toBe("minmax(0, 1fr)");
    expect(document.querySelector("[data-mode]")!.hasAttribute("data-maximized")).toBe(true);
    expect(screen.getAllByRole("banner")[0].contains(screen.getByRole("button", { name: "Build" }))).toBe(true);
    const restore = within(header).getByRole("button", { name: "Restore" });
    expect(restore.title).toBe(RESTORE_TITLE);
    expect(localStorage.getItem(LAYOUT_KEY) ?? "").not.toMatch(/maxim/); // maximized state is not persisted

    await userEvent.click(restore);
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
    expect(screen.getByRole("tablist", { name: "Editor pane" })).toBeDefined();
    expect(within(header).getByRole("button", { name: "Maximize" })).toBeDefined();
    expect(grid().style.getPropertyValue("--columns")).toBe(
      "minmax(16rem, 22rem) minmax(16rem, 1fr) minmax(24rem, 1.15fr)",
    );
  });

  it("restores the panes with Esc, keeping the editor's focus; Esc again goes to the console", async () => {
    await building();
    const view = await openRoomVerb("fumble");
    await userEvent.click(within(panel()).getByRole("button", { name: "Maximize" }));
    view.focus();
    await userEvent.keyboard("{Escape}");
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
    expect(view.hasFocus).toBe(true);
    await userEvent.keyboard("{Escape}");
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Command" }));
  });

  it("stays maximized for a verb opened meanwhile, and is not after a reload", async () => {
    await building();
    // Trigger an error in the console so a traceback link to the verb is rendered.
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "fumble{Enter}");
    const link = await screen.findByRole("button", { name: `Open #${FIRST_ROOM}.fumble at line 4` });
    await searchAndChoose("Merlin", `Merlin #${MERLIN}`);
    const merlin = await screen.findByRole("article", { name: `Merlin (#${MERLIN})` });
    await userEvent.click(within(within(merlin).getByRole("region", { name: "Verbs" })).getByRole("button", { name: verbNamed("inventory") }));
    await codeView(`Source of #${PLAYER}.inventory`);
    await userEvent.click(within(panel()).getByRole("button", { name: "Maximize" }));
    expect(panes()).toEqual(["Editor"]);

    fireEvent.click(link); // simulate opening another verb while maximized
    expect(await codeView(`Source of #${FIRST_ROOM}.fumble`)).toBeDefined();
    expect(panes()).toEqual(["Editor"]);
    expect(within(panel()).getByRole("button", { name: "Restore" })).toBeDefined();

    cleanup();
    render(<App />);
    await screen.findAllByRole("article");
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
  });

  it("gives the panes back to close what it holds, to show an object, and to play", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ALICE).props.story = { value: "Once.\nTwice.", owner: ALICE, perms: "rw", defines: true };
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    const alice = await screen.findByRole("article", { name: `Alice (#${ALICE})` });
    await userEvent.click(within(alice).getByRole("button", { name: "Edit story" }));
    await codeView(`Text of #${ALICE}.story`);

    // TextEditor also supports maximize; clicking an object chip restores the panes.
    await userEvent.click(within(panel()).getByRole("button", { name: "Maximize" }));
    expect(panes()).toEqual(["Editor"]);
    await userEvent.click(within(panel()).getAllByRole("button", { name: `#${ALICE} Alice` })[0]);
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);

    await userEvent.click(within(panel()).getByRole("button", { name: "Maximize" }));
    await userEvent.click(within(panel()).getByRole("button", { name: "Close" }));
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);

    const shown = await screen.findByRole("article", { name: `Alice (#${ALICE})` });
    await userEvent.click(within(shown).getByRole("button", { name: "Edit story" }));
    await codeView(`Text of #${ALICE}.story`);
    await userEvent.click(within(panel()).getByRole("button", { name: "Maximize" }));
    await userEvent.click(screen.getByRole("button", { name: "Build" })); // switch to play mode
    await userEvent.click(screen.getByRole("button", { name: "Build" })); // switch back to build mode
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
  });

  it("has no Maximize one pane at a time, on a phone's width or with Columns 1, where its tab has the width", async () => {
    atWidth(800);
    await building();
    await userEvent.click(within(screen.getByRole("tablist", { name: "Panes" })).getByRole("tab", { name: "Objects" }));
    await openRoomVerb("fumble");
    await waitFor(() => expect(within(panel()).getByRole("button", { name: "Close" })).toBeDefined());
    expect(within(panel()).queryByRole("button", { name: "Maximize" })).toBeNull();

    // Wide viewport with Columns=1 also omits Maximize.
    cleanup();
    localStorage.setItem(LAYOUT_KEY, JSON.stringify({ columns: 1 }));
    atWidth(1600);
    await building();
    await userEvent.click(within(screen.getByRole("tablist", { name: "Panes" })).getByRole("tab", { name: "Objects" }));
    await openRoomVerb("fumble");
    await waitFor(() => expect(within(panel()).getByRole("button", { name: "Close" })).toBeDefined());
    expect(within(panel()).queryByRole("button", { name: "Maximize" })).toBeNull();

    // Two-column mode offers Maximize because another column is visible.
    cleanup();
    localStorage.removeItem(LAYOUT_KEY); // clear saved layout so Objects starts active instead of Editor
    atWidth(1100);
    await building();
    await openRoomVerb("fumble");
    await userEvent.click(within(panel()).getByRole("button", { name: "Maximize" }));
    expect(panes()).toEqual(["Editor"]);
    await userEvent.click(within(panel()).getByRole("button", { name: "Restore" }));
    expect(panes()).toEqual(["Console", "Editor"]);
  });
});
