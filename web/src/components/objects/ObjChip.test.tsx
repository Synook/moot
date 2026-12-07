// Verifies that `ObjChip` remounts as a new DOM element when its object ID or name changes,
// avoiding stale browser layout widths in Parent, Owner, Location, and ObjectPicker displays.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALICE, CHATTERBOX, FIRST_ROOM, MERLIN, PET, THING } from "../../mock/server";
import type { Me } from "../../moot";
import { make, mockServer } from "../../test/helpers";
import { ObjChip, OpenObject } from "./ObjChip";
import { ObjectBrowser } from "./ObjectBrowser";

const merlin: Me = { login: "merlin", player: MERLIN, name: "Merlin", wizard: true };

const fact = (article: HTMLElement, name: string) =>
  within(article).getByText(name, { selector: "dt" }).nextElementSibling as HTMLElement;
/** Returns the object chip inside a metadata `<dd>` (before any action link). */
const chipOf = (dd: HTMLElement) => dd.querySelector("button[title], span[title]") as HTMLElement;

describe("ObjChip, changed where it is", () => {
  it("is a new element for another object, or another name, and the same one otherwise", () => {
    mockServer({ loggedIn: "merlin" });
    const chip = (id: number, name: string) => (
      <OpenObject.Provider value={vi.fn()}>
        <p>
          <ObjChip id={id} name={name} />
        </p>
      </OpenObject.Provider>
    );
    const { rerender, container } = render(chip(THING, "Generic Thing"));
    const first = container.querySelector("button")!;
    expect(first.textContent).toBe(`#${THING} Generic Thing`);

    rerender(chip(THING, "Generic Thing"));
    expect(container.querySelector("button")).toBe(first); // Unchanged props reuse the element.

    rerender(chip(CHATTERBOX, "Generic Chatterbox, a much longer name"));
    const second = container.querySelector("button")!;
    expect(second).not.toBe(first);
    expect(first.isConnected).toBe(false);
    expect([second.textContent, second.title]).toEqual([
      `#${CHATTERBOX} Generic Chatterbox, a much longer name`,
      `Generic Chatterbox, a much longer name (#${CHATTERBOX})`,
    ]);

    rerender(chip(CHATTERBOX, "Polly"));
    expect(container.querySelector("button")).not.toBe(second); // Rename forces a fresh element.
    expect(container.querySelector("button")!.textContent).toBe(`#${CHATTERBOX} Polly`);
  });

  it("renders the view's Parent afresh once it is changed, and the picker's choice as another is chosen", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const pet = make(server, { parent: PET, name: "Tibbles", where: "here" });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${pet.id} Tibbles` }));
    const article = await screen.findByRole("article", { name: `Tibbles (#${pet.id})` });
    const before = chipOf(fact(article, "Parent"));
    expect(before.textContent).toBe(`#${PET} Generic Pet`);

    await userEvent.click(within(article).getByRole("button", { name: "Change the parent of Tibbles" }));
    const form = within(article).getByRole("form", { name: "Change the parent of Tibbles" });
    const field = within(form).getByRole("searchbox", { name: "New parent" });
    await userEvent.type(field, `#${THING}{Enter}`);
    const picked = await within(form).findByRole("button", { name: `#${THING} Generic Thing` });
    await userEvent.type(field, `#${CHATTERBOX}{Enter}`);
    const repicked = await within(form).findByRole("button", { name: `#${CHATTERBOX} Generic Chatterbox` });
    expect(repicked).not.toBe(picked);
    expect(picked.isConnected).toBe(false);

    await userEvent.click(within(form).getByRole("button", { name: "Change parent" }));
    await waitFor(() => expect(chipOf(fact(article, "Parent")).textContent).toBe(`#${CHATTERBOX} Generic Chatterbox`));
    expect(chipOf(fact(article, "Parent"))).not.toBe(before);
    expect(before.isConnected).toBe(false);
  });

  it("renders the view's Owner and Location afresh once they change", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const pet = make(server, { parent: PET, name: "Tibbles", where: "here" });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${pet.id} Tibbles` }));
    const article = await screen.findByRole("article", { name: `Tibbles (#${pet.id})` });
    const [owner, location] = [chipOf(fact(article, "Owner")), chipOf(fact(article, "Location"))];
    expect([owner.textContent, location.textContent]).toEqual([`#${MERLIN} Merlin`, `#${FIRST_ROOM} The First Room`]);

    await userEvent.click(within(article).getByRole("button", { name: "Give Tibbles to…" }));
    const give = within(article).getByRole("form", { name: "Give Tibbles to someone else" });
    await userEvent.type(within(give).getByRole("searchbox", { name: "New owner" }), `#${ALICE}{Enter}`);
    await within(give).findByRole("button", { name: `#${ALICE} Alice` });
    await userEvent.click(within(give).getByRole("button", { name: "Give" }));
    await waitFor(() => expect(chipOf(fact(article, "Owner")).textContent).toBe(`#${ALICE} Alice`));
    expect(owner.isConnected).toBe(false);

    await userEvent.click(within(article).getByRole("button", { name: "Move Tibbles" }));
    const move = within(article).getByRole("form", { name: "Move Tibbles" });
    await userEvent.click(within(move).getByRole("radio", { name: "In my inventory" }));
    await userEvent.click(within(move).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(chipOf(fact(article, "Location")).textContent).toBe(`#${MERLIN} Merlin`));
    expect(location.isConnected).toBe(false);
  });
});
