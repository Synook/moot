// Tests automatic diagnostic rechecking when another verb is saved: open tabs with diagnostics
// re-run check if the saved verb could resolve a call on `this`.

import { createRef } from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { FIRST_ROOM, MERLIN, PET, ROCK, type MockServer } from "../../mock/server";
import { atWidth, codeView, make, mockServer, searchAndChoose, sent, startIn, verbNamed } from "../../test/helpers";
import { VerbEditor, type VerbEditorHandle } from "./VerbEditor";

/** Adds an executable verb owned by Merlin on object `on`. */
function give(server: MockServer, on: number, name: string, source: string) {
  server.obj(on).verbs[name] = { source, commands: [], owner: MERLIN, perms: "rx", history: [] };
}

const OBEY = "def obey(text: str):\n    this.fetch(text)\n";
const FETCH = "def fetch(text: str):\n    pass\n";
const NO_FETCH = "There is no property or verb `fetch` on this.";
const checks = (server: MockServer) => sent(server, "POST", "/api/check").length;

describe("VerbEditor, a verb checked again as another is saved", () => {
  it("checks again a verb that shows problems and calls one saved on an object it is made from", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const rex = make(server, { parent: PET, name: "Rex", where: "here" }).id;
    give(server, rex, "obey", OBEY);
    const editor = createRef<VerbEditorHandle>();
    render(<VerbEditor ref={editor} target={{ object: rex, verb: "obey", seq: 1 }} />);
    await codeView();
    await userEvent.click(screen.getByRole("button", { name: /^Check #/ }));
    await screen.findByText(NO_FETCH);
    // Saving `fetch` on the parent prototype resolves the error in `rex.obey`.
    give(server, PET, "fetch", FETCH);
    const before = checks(server);
    editor.current!.recheck!({ object: PET, verb: "fetch" });
    expect(await screen.findByText(`Checked again after #${PET}.fetch was saved. No problems.`)).toBeDefined();
    expect(screen.queryByText(NO_FETCH)).toBeNull();
    expect(checks(server)).toBe(before + 1);
  });

  it("checks again nothing a save cannot change: a verb with no problems, one of another object, or a nearer one", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const rex = make(server, { parent: PET, name: "Rex", where: "here" }).id;
    give(server, rex, "obey", OBEY);
    const editor = createRef<VerbEditorHandle>();
    render(<VerbEditor ref={editor} target={{ object: rex, verb: "obey", seq: 1 }} />);
    await codeView();
    // No diagnostics shown: skip recheck.
    editor.current!.recheck!({ object: rex, verb: "sit" });
    await userEvent.click(screen.getByRole("button", { name: /^Check #/ }));
    await screen.findByText(NO_FETCH);
    const before = checks(server);
    // Unrelated object (ROCK): skip recheck.
    give(server, ROCK, "fetch", FETCH);
    editor.current!.recheck!({ object: ROCK, verb: "fetch" });
    // Rex defines its own `fetch`, shadowing PET's: skip recheck.
    give(server, rex, "fetch", "def fetch():\n    pass\n");
    give(server, PET, "fetch", FETCH);
    editor.current!.recheck!({ object: PET, verb: "fetch" });
    // Same verb: skip recheck.
    editor.current!.recheck!({ object: rex, verb: "obey" });
    await waitFor(() => expect(sent(server, "GET", `/api/objects/${rex}`).length).toBeGreaterThanOrEqual(2));
    expect(checks(server)).toBe(before);
    expect(screen.getByText(NO_FETCH)).toBeDefined();
  });
});

describe("Workspace, a tab checked again as another tab saves", () => {
  it("takes away obey's error as fetch is saved, with no Check pressed, and checks no tab it cannot change", async () => {
    atWidth(1440);
    startIn("build");
    const server = mockServer({ loggedIn: "merlin" });
    give(server, FIRST_ROOM, "obey", OBEY);
    give(server, ROCK, "roll", "def roll():\n    this.fetch()\n");
    render(<App />);
    const room = await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    const verbs = () => within(screen.getAllByRole("article")[0]).getByRole("region", { name: "Verbs" });
    // Save `obey` before `fetch` exists so it shows a missing-member error.
    await userEvent.click(within(verbs()).getByRole("button", { name: verbNamed("obey") }));
    await codeView(`Source of #${FIRST_ROOM}.obey`);
    await userEvent.click(screen.getByRole("button", { name: `Save verb #${FIRST_ROOM}.obey` }));
    const obey = screen.getByRole("tabpanel", { name: `#${FIRST_ROOM}.obey` });
    expect(await within(obey).findByText("Saved, with 1 error.")).toBeDefined();
    expect(within(obey).getByText(NO_FETCH)).toBeDefined();
    // Open `ROCK.roll`, which has an unrelated missing `fetch` error.
    await searchAndChoose("rock", `a grey rock #${ROCK}`);
    await screen.findByRole("article", { name: `a grey rock (#${ROCK})` });
    await userEvent.click(within(verbs()).getByRole("button", { name: verbNamed("roll") }));
    await codeView(`Source of #${ROCK}.roll`);
    const roll = screen.getByRole("tabpanel", { name: `#${ROCK}.roll` });
    await userEvent.click(within(roll).getByRole("button", { name: `Check #${ROCK}.roll` }));
    expect(await within(roll).findByText(NO_FETCH)).toBeDefined();
    // Create and save `fetch` on FIRST_ROOM in a new tab.
    await searchAndChoose("First", `The First Room #${FIRST_ROOM}`);
    await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` });
    expect(room).toBeDefined();
    await userEvent.click(within(screen.getAllByRole("article")[0]).getByRole("button", { name: "Add verb" }));
    await userEvent.type(screen.getByLabelText("Verb name"), "fetch{Enter}");
    await codeView(`Source of #${FIRST_ROOM}.fetch`);
    const before = checks(server);
    await userEvent.click(screen.getByRole("button", { name: `Save verb #${FIRST_ROOM}.fetch` }));
    // The hidden `obey` tab automatically rechecks and clears its error.
    await waitFor(() => expect(within(obey).queryByText(NO_FETCH)).toBeNull());
    expect(
      within(obey).getByText(`Checked again after #${FIRST_ROOM}.fetch was saved. No problems.`),
    ).toBeDefined();
    expect(sent(server, "POST", "/api/check").slice(before).map((r) => (r.body as { verb: string }).verb)).toEqual([
      "obey",
    ]);
    expect(within(roll).getByText(NO_FETCH)).toBeDefined(); // unrelated ROCK.roll error remains unchanged
  });
});
