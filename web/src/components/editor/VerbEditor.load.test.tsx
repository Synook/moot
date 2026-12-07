// Tests lazy loading of the CodeEditor chunk: VerbEditor and TextEditor render loading placeholders
// alongside their headers and toolbars until the chunk resolves.

import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ALICE, ROOM } from "../../mock/server";
import { codeView, mockServer } from "../../test/helpers";
import { TextEditor } from "./TextEditor";
import { VerbEditor } from "./VerbEditor";

// Defer the CodeEditor chunk import until the test releases it, tracking load count.
const chunk = vi.hoisted(() => {
  let release = () => {};
  const here = new Promise<void>((resolve) => (release = resolve));
  return { asked: 0, here, release: () => release() };
});
vi.mock("../../editor/editor", async (importOriginal) => {
  chunk.asked += 1;
  await chunk.here;
  return importOriginal();
});

const LOADING = "Loading the editor…";

describe("the verb and text editors, while the editor's chunk loads", () => {
  it("keep the editor's place, saying it is loading, and then show the editor there", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    server.obj(ALICE).props.note = { value: "A note.", owner: ALICE, perms: "rw", defines: true };
    render(
      <>
        <VerbEditor target={{ object: ROOM, verb: "look", seq: 1 }} />
        <TextEditor target={{ object: ALICE, prop: "note", seq: 1 }} />
      </>,
    );
    const places = await screen.findAllByText(LOADING);
    expect(places).toHaveLength(2);
    for (const place of places) expect(place.parentElement!.className).toMatch(/code/); // rendered inside the code container
    expect(screen.getByRole("button", { name: /^Save verb/ })).toBeDefined();
    expect(screen.getByRole("button", { name: /^Save property/ })).toBeDefined();
    expect(screen.getByRole("heading", { name: `#${ROOM}.look` })).toBeDefined();
    expect(screen.queryByTestId("code-editor")).toBeNull();
    await waitFor(() => expect(chunk.asked).toBe(1));

    chunk.release();
    expect((await codeView(`Source of #${ROOM}.look`)).state.doc.length).toBeGreaterThan(0);
    expect((await codeView(`Text of #${ALICE}.note`)).state.doc.toString()).toBe("A note.");
    expect(screen.queryByText(LOADING)).toBeNull();
    expect(chunk.asked).toBe(1);
  });
});
