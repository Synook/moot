// Tests for LockLine, FeaturesSection, ParentForm, and OwnerForm in ObjectBrowser.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALICE, CHATTERBOX, FIRST_ROOM, MERLIN, PET, ROCK, THING, type MockServer } from "../../mock/server";
import type { Me } from "../../moot";
import { make, mockServer, openAt, searchAndChoose, sent } from "../../test/helpers";
import { ObjectBrowser } from "./ObjectBrowser";
import { CHOOSE_OWNER, keyValue, objectsIn } from "./ObjectControls";

const alice: Me = { login: "alice", player: ALICE, name: "Alice" };
const merlin: Me = { login: "merlin", player: MERLIN, name: "Merlin" };

const view = (name: string | RegExp) => screen.findByRole("article", { name });
const fact = (article: HTMLElement, name: string) =>
  within(article).queryByText(name, { selector: "dt" })?.nextElementSibling as HTMLElement | undefined;
const puts = (server: MockServer, path: string) => sent(server, "PUT", path).map((r) => r.body);

/** Creates Alice's pet in the first room and opens it in `ObjectBrowser`. */
async function showPet(server: MockServer, me: Me = alice) {
  const pet = make(server, { parent: PET, name: "Tibbles", where: "here" });
  render(<ObjectBrowser me={me} onOpenVerb={vi.fn()} />);
  await userEvent.click(await screen.findByRole("button", { name: `#${pet.id} Tibbles` }));
  return { pet, article: await view(`Tibbles (#${pet.id})`) };
}

/** Selects object `id` in the `ObjectPicker` labeled `label`. */
async function pick(scope: HTMLElement, label: string, id: number) {
  await userEvent.type(within(scope).getByLabelText(label), `#${id}{Enter}`);
}

describe("keys", () => {
  it("reads and writes what gets past a lock: one object, a list of them, or none", () => {
    expect(objectsIn({ __obj__: 7 })).toEqual([7]);
    expect(objectsIn([{ __obj__: 7 }, "x", { __obj__: 8 }, { __obj__: 7 }])).toEqual([7, 8]);
    expect([objectsIn(null), objectsIn("#7"), objectsIn(undefined)]).toEqual([[], [], []]);
    expect([keyValue([]), keyValue([7]), keyValue([7, 8])]).toEqual([
      null,
      { __obj__: 7 },
      [{ __obj__: 7 }, { __obj__: 8 }],
    ]);
  });
});

describe("ObjectBrowser, the Lock line", () => {
  it("shows what gets past the lock, and changes it: one key, several, and none", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { pet, article } = await showPet(server);
    const path = `/api/objects/${pet.id}/props/key`;
    const lock = fact(article, "Lock")!;
    expect(lock.textContent).toBe("nonechange"); // Clear button hidden when unlocked.
    await userEvent.click(within(lock).getByRole("button", { name: "Change the lock of Tibbles" }));
    const form = within(article).getByRole("form", { name: "The lock of Tibbles" });
    expect(within(form).getByText("No keys, so it is not locked.")).toBeDefined();
    await pick(form, "Add a key", ROCK);
    await pick(form, "Add a key", ALICE);
    const chosen = await within(form).findByRole("list", { name: "Keys chosen" });
    await waitFor(() => expect(within(chosen).getAllByRole("listitem")).toHaveLength(2));
    await userEvent.click(await within(chosen).findByRole("button", { name: `Remove #${ALICE} Alice from the keys` }));
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(fact(article, "Lock")!.textContent).toBe(`#${ROCK} a grey rockchangeclear`));
    expect(puts(server, path)).toEqual([{ value: { __obj__: ROCK } }]);

    await userEvent.click(within(fact(article, "Lock")!).getByRole("button", { name: "Change the lock of Tibbles" }));
    const again = within(article).getByRole("form", { name: "The lock of Tibbles" });
    await pick(again, "Add a key", ALICE);
    await waitFor(() => expect(within(within(again).getByRole("list")).getAllByRole("listitem")).toHaveLength(2));
    await userEvent.click(within(again).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(fact(article, "Lock")!.textContent).toBe(`#${ROCK} a grey rock#${ALICE} Alicechangeclear`),
    );
    expect(puts(server, path).at(-1)).toEqual({ value: [{ __obj__: ROCK }, { __obj__: ALICE }] });

    await userEvent.click(within(fact(article, "Lock")!).getByRole("button", { name: "Clear the lock of Tibbles" }));
    await waitFor(() => expect(fact(article, "Lock")!.textContent).toBe("nonechange"));
    expect(puts(server, path).at(-1)).toEqual({ value: null });
    expect(server.obj(pet.id).props.key.value).toBeNull();
  });

  // Prototypes that declare `key` (such as locked doors) edit it in Settings only, hiding the duplicate Lock row.
  it("is the key field in Settings alone where the prototype declares the key, as a locked door's does", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const proto = make(server, { parent: PET, name: "generic locked door", where: "inventory" }).id;
    server.obj(proto).props.declarations = {
      value: {
        locked: { type: "bool", description: "Whether only you and whoever has its key can go through.", default: true },
        key: { type: "obj", description: "The thing that unlocks it.", default: null },
      },
      owner: ALICE,
      perms: "rc",
      defines: true,
    };
    server.obj(proto).props.locked = { value: true, owner: ALICE, perms: "rc", defines: true };
    const door = make(server, { parent: proto, name: "an oak door", where: "here" }).id;
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${door} an oak door` }));
    const article = await view(`an oak door (#${door})`);
    const settings = within(article).getByRole("form", { name: "Settings of an oak door" });
    // Declared `key` appears in Settings alongside `locked`, with no separate Lock metadata row.
    expect(fact(article, "Lock")).toBeUndefined();
    expect(within(article).queryByRole("button", { name: /lock of an oak door/ })).toBeNull();
    expect(within(settings).getByLabelText("locked")).toHaveProperty("checked", true);
    const key = within(settings).getByLabelText("key") as HTMLInputElement;
    await userEvent.type(key, `#${ROCK}{Enter}`);
    await userEvent.click(within(settings).getByRole("button", { name: "Save settings" }));
    await within(settings).findByText("Saved.");
    expect(puts(server, `/api/objects/${door}/props/key`)).toEqual([{ value: { __obj__: ROCK } }]);
    expect(fact(article, "Lock")).toBeUndefined();
    // Objects without a declared `key` property on their prototype still show the Lock metadata row.
    const box = make(server, { parent: PET, name: "a wooden box", where: "here" }).id;
    await searchAndChoose("wooden", `a wooden box #${box}`);
    const plain = await view(`a wooden box (#${box})`);
    expect(fact(plain, "Lock")!.textContent).toBe("nonechange");
    expect(within(plain).queryByRole("form", { name: "Settings of a wooden box" })?.textContent ?? "").not.toMatch(
      /^key|The thing that unlocks it/,
    );
  });

  it("reads in lower case, as the other facts' links do: change, give to… and move", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const pet = make(server, { parent: PET, name: "Tibbles", where: "here" });
    server.obj(pet.id).props.key = { value: { __obj__: ROCK }, owner: MERLIN, perms: "rc", defines: false };
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${pet.id} Tibbles` }));
    const article = await view(`Tibbles (#${pet.id})`);
    // Collect inline action links (text and aria-label) for each metadata fact.
    const links = (name: string) =>
      within(fact(article, name)!)
        .getAllByRole("button")
        .filter((b) => b.classList.contains("link"))
        .map((b) => [b.textContent, b.getAttribute("aria-label")]);
    expect(["Parent", "Owner", "Location", "Lock"].map(links)).toEqual([
      [["change", "Change the parent of Tibbles"]],
      [["give to…", "Give Tibbles to…"]],
      [["move", "Move Tibbles"]],
      [
        ["change", "Change the lock of Tibbles"],
        ["clear", "Clear the lock of Tibbles"],
      ],
    ]);
    // All fact action links use lowercase text and non-empty tooltips.
    for (const link of within(article).getAllByRole("button", { name: /^(Change the|Clear the|Give|Move) / })) {
      if (!link.classList.contains("link")) continue;
      expect(link.textContent).toBe(link.textContent!.toLowerCase());
      expect(link.title, link.textContent!).not.toBe("");
    }
  });

  it("says why the lock was not changed", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { pet, article } = await showPet(server);
    server.obj(pet.id).owner = MERLIN; // Transferred concurrently.
    await userEvent.click(within(fact(article, "Lock")!).getByRole("button", { name: "Change the lock of Tibbles" }));
    const form = within(article).getByRole("form", { name: "The lock of Tibbles" });
    await pick(form, "Add a key", ROCK);
    await within(form).findByRole("list", { name: "Keys chosen" });
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    expect((await within(form).findByRole("alert")).textContent).toBe("Not changed: You can't change that property.");
  });

  it("is only for its owner, or a wizard, and only for what has a key", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { pet, article } = await showPet(server);
    expect(fact(article, "Lock")).toBeDefined();
    await searchAndChoose("grey rock", `a grey rock #${ROCK}`);
    expect(fact(await view(`a grey rock (#${ROCK})`), "Lock")).toBeUndefined(); // No `key` property.
    server.obj(pet.id).owner = MERLIN;
    await searchAndChoose("Tibbles", `Tibbles #${pet.id}`);
    expect(fact(await view(`Tibbles (#${pet.id})`), "Lock")).toBeUndefined(); // Not owned by viewer.
  });
});

describe("ObjectBrowser, features", () => {
  it("lists the player's own features, and adds and removes them, as @add-feature would", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    const poses = server.posesId;
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    await searchAndChoose("Alice", `Alice #${ALICE}`);
    const article = await view(`Alice (#${ALICE})`);
    const section = within(article).getByRole("region", { name: "Features" });
    const list = within(section).getByRole("list", { name: "Features of Alice" });
    expect(await within(list).findByText("social poses")).toBeDefined();
    const path = `/api/objects/${ALICE}/props/features`;

    await userEvent.click(within(section).getByRole("button", { name: "Add a feature…" }));
    // Reject objects Alice cannot add as features (unowned non-feature, room, duplicate).
    await pick(section, "Add a feature", ROCK);
    expect((await within(section).findByRole("alert")).textContent).toBe(
      `Alice can't have a grey rock #${ROCK} as a feature. It isn't theirs or fertile, and its owner hasn't made it a feature.`,
    );
    await pick(section, "Add a feature", FIRST_ROOM);
    await waitFor(() =>
      expect(within(section).getByRole("alert").textContent).toBe(
        `The First Room #${FIRST_ROOM} can't be a feature. A feature is a thing.`,
      ),
    );
    await pick(section, "Add a feature", poses);
    await waitFor(() => expect(within(section).getByRole("alert").textContent).toBe(`#${poses} is a feature already.`));
    expect(puts(server, path)).toEqual([]);
    // Alice's own lamp succeeds.
    await pick(section, "Add a feature", lamp.id);
    await waitFor(() => expect(puts(server, path)).toEqual([{ value: [{ __obj__: poses }, { __obj__: lamp.id }] }]));
    const shown = within(await view(`Alice (#${ALICE})`)).getByRole("region", { name: "Features" });
    await within(shown).findByText("a lamp");

    await userEvent.click(
      await within(shown).findByRole("button", { name: `Remove #${poses} social poses from the features` }),
    );
    await waitFor(() => expect(puts(server, path).at(-1)).toEqual({ value: [{ __obj__: lamp.id }] }));
    await waitFor(() =>
      expect(within(within(article).getByRole("region", { name: "Features" })).queryByText("social poses")).toBeNull(),
    );
  });

  it("is on a player's own view, and on anyone's for a wizard", async () => {
    mockServer({ loggedIn: "alice" });
    const { unmount } = render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    await searchAndChoose("Merlin", `Merlin #${MERLIN}`);
    expect(within(await view(`Merlin (#${MERLIN})`)).queryByRole("region", { name: "Features" })).toBeNull();
    unmount();
    openAt("/"); // Reset URL so the browser opens in the current room.
    mockServer({ loggedIn: "merlin" });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    await searchAndChoose("Alice", `Alice #${ALICE}`);
    const section = within(await view(`Alice (#${ALICE})`)).getByRole("region", { name: "Features" });
    expect(within(section).getByText(/^Things whose commands Alice has/)).toBeDefined();
  });
});

/** Returns the inline "change" button in the Parent row, if present. */
const changeLink = (article: HTMLElement) =>
  within(fact(article, "Parent")!).queryByRole("button", { name: /^Change the parent of / });

describe("ObjectBrowser, change, after the Parent", () => {
  it("gives what the player owns another parent, with POST .../chparent, and shows the view it returns", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { pet, article } = await showPet(server);
    const path = `/api/objects/${pet.id}/chparent`;
    const before = sent(server, "GET", `/api/objects/${pet.id}`).length;
    const link = changeLink(article)!;
    expect([link.textContent, link.getAttribute("aria-label")]).toEqual(["change", "Change the parent of Tibbles"]);
    expect(link.previousElementSibling?.textContent).toBe(`#${PET} Generic Pet`);
    await userEvent.click(link);
    const form = within(fact(article, "Parent")!).getByRole("form", { name: "Change the parent of Tibbles" });
    expect(within(form).getByText(/^It is made from Generic Pet \(#\d+\) now\./)).toBeDefined();
    await userEvent.click(within(form).getByRole("button", { name: "Change parent" }));
    expect(within(form).getByRole("alert").textContent).toBe(
      "Choose its new parent by its name or #number.",
    );
    expect(sent(server, "POST", path)).toEqual([]);

    await pick(form, "New parent", CHATTERBOX);
    await within(form).findByRole("button", { name: `#${CHATTERBOX} Generic Chatterbox` });
    await userEvent.click(within(form).getByRole("button", { name: "Change parent" }));
    await waitFor(() =>
      expect(fact(article, "Parent")!.textContent).toBe(`#${CHATTERBOX} Generic Chatterboxchange`),
    );
    expect(within(article).queryByRole("form", { name: "Change the parent of Tibbles" })).toBeNull();
    expect(sent(server, "POST", path).map((r) => r.body)).toEqual([{ parent: CHATTERBOX }]);
    expect(sent(server, "GET", `/api/objects/${pet.id}`)).toHaveLength(before); // updated from POST response without re-fetching
    expect(server.obj(pet.id).parent).toBe(CHATTERBOX);
  });

  it("says why not: a parent not theirs to make things from, its own child, or one others are made from", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { pet, article } = await showPet(server);
    const change = async (to: number) => {
      if (!within(article).queryByRole("form", { name: "Change the parent of Tibbles" })) {
        await userEvent.click(changeLink(article)!);
      }
      const form = within(article).getByRole("form", { name: "Change the parent of Tibbles" });
      await pick(form, "New parent", to);
      await within(form).findByRole("button", { name: new RegExp(`^#${to} `) });
      await userEvent.click(within(form).getByRole("button", { name: "Change parent" }));
      return (await within(form).findByRole("alert")).textContent;
    };
    expect(await change(ROCK)).toBe(
      `Not changed: #${ALICE} may not make children of #${ROCK}, which is neither fertile nor theirs`,
    ); // 403
    // 400
    expect(await change(pet.id)).toBe(`Not changed: #${pet.id} is made from #${pet.id}, so it cannot be its parent`);
    make(server, { parent: pet.id, name: "a kitten", where: "inventory" });
    expect(await change(CHATTERBOX)).toBe(
      `Not changed: #${pet.id} has children, made from it, so only a wizard may change its parent`,
    ); // 409
    expect(server.obj(pet.id).parent).toBe(PET);
  });

  it("is only for what the player owns, or anything for a wizard", async () => {
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    await searchAndChoose("grey rock", `a grey rock #${ROCK}`);
    expect(changeLink(await view(`a grey rock (#${ROCK})`))).toBeNull();
  });
});

describe("ObjectBrowser, give to…, after the Owner", () => {
  /** Returns the inline "give to…" button in the Owner row, if present. */
  const giveLink = (article: HTMLElement) =>
    within(fact(article, "Owner")!).queryByRole("button", { name: /^Give .* to…$/ });

  /** Creates Alice's pet containing a toy and renders it for wizard Merlin. */
  async function petForMerlin(server: MockServer) {
    const pet = make(server, { parent: PET, name: "Tibbles", where: "here" });
    const toy = make(server, { parent: THING, name: "a ball of wool", where: "inventory" });
    server.obj(pet.id).owner = ALICE;
    Object.assign(server.obj(toy.id), { owner: ALICE, location: pet.id });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} onQuotaChanged={onQuotaChanged} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${pet.id} Tibbles` }));
    return { pet, toy, article: await view(`Tibbles (#${pet.id})`) };
  }
  const onQuotaChanged = vi.fn();

  it("gives an object to someone else, for a wizard, with PUT .../owner, and with its things if ticked", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const { pet, toy, article } = await petForMerlin(server);
    const path = `/api/objects/${pet.id}/owner`;
    const link = giveLink(article)!;
    expect([link.textContent, link.getAttribute("aria-label")]).toEqual(["give to…", "Give Tibbles to…"]);
    expect(link.previousElementSibling?.textContent).toBe(`#${ALICE} Alice`);
    await userEvent.click(link);
    const form = within(fact(article, "Owner")!).getByRole("form", { name: "Give Tibbles to someone else" });
    expect(giveLink(article)).toBeNull(); // replaced by the form's Cancel button
    expect(within(form).getByText(/^Alice \(#\d+\) owns it now/).textContent).toBe(
      `Alice (#${ALICE}) owns it now. The new owner also gets what on it was the old owner’s, so it works for them ` +
        "as before.",
    );
    // Submitting without choosing a new owner fails locally.
    await userEvent.click(within(form).getByRole("button", { name: "Give" }));
    expect(within(form).getByRole("alert").textContent).toBe(CHOOSE_OWNER);
    expect(puts(server, path)).toEqual([]);

    // Transfer to Merlin with contents enabled: the toy moves with the pet.
    const things = within(form).getByRole("checkbox", { name: "with its things" }) as HTMLInputElement;
    expect(things.checked).toBe(false);
    await userEvent.click(things);
    await pick(form, "New owner", MERLIN);
    await within(form).findByRole("button", { name: `#${MERLIN} Merlin` });
    await userEvent.click(within(form).getByRole("button", { name: "Give" }));
    await waitFor(() => expect(fact(article, "Owner")!.textContent).toBe(`#${MERLIN} Merlingive to…`));
    expect(within(article).queryByRole("form", { name: "Give Tibbles to someone else" })).toBeNull();
    expect(puts(server, path)).toEqual([{ owner: MERLIN, contents: true }]);
    expect([server.obj(pet.id).owner, server.obj(toy.id).owner]).toEqual([MERLIN, MERLIN]);
    expect(onQuotaChanged).toHaveBeenCalled();

    // Transfer back to Alice without contents: the toy stays Merlin's.
    await userEvent.click(giveLink(article)!);
    const again = within(article).getByRole("form", { name: "Give Tibbles to someone else" });
    await pick(again, "New owner", ALICE);
    await within(again).findByRole("button", { name: `#${ALICE} Alice` });
    await userEvent.click(within(again).getByRole("button", { name: "Give" }));
    await waitFor(() => expect(server.obj(pet.id).owner).toBe(ALICE));
    expect(puts(server, path).at(-1)).toEqual({ owner: ALICE });
    expect(server.obj(toy.id).owner).toBe(MERLIN);
  });

  it("says why the server will not give it, and keeps the form", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const { pet } = await petForMerlin(server);
    const hers = [...server.objects.values()].filter((o) => o.owner === ALICE && o.id !== ALICE).length;
    server.quotas.set(ALICE, hers); // at quota limit
    const rock = make(server, { parent: THING, name: "a pebble", where: "here" });
    await searchAndChoose("pebble", `a pebble #${rock.id}`);
    const pebble = await view(`a pebble (#${rock.id})`);
    await userEvent.click(giveLink(pebble)!);
    const form = within(pebble).getByRole("form", { name: "Give a pebble to someone else" });
    await pick(form, "New owner", ALICE);
    await within(form).findByRole("button", { name: `#${ALICE} Alice` });
    await userEvent.click(within(form).getByRole("button", { name: "Give" }));
    expect((await within(form).findByRole("alert")).textContent).toBe(
      `Not given: #${ALICE} already owns ${hers} objects, and may own at most ${hers}`,
    ); // 429
    expect(server.obj(rock.id).owner).toBe(MERLIN);
    expect(server.obj(pet.id).owner).toBe(ALICE);
    expect(within(pebble).getByRole("form", { name: "Give a pebble to someone else" })).toBe(form);
  });

  it("is a wizard's alone", async () => {
    const { article } = await showPet(mockServer({ loggedIn: "alice" }));
    expect(giveLink(article)).toBeNull();
  });

  it("is not for a player, who owns themself", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    expect(giveLink(await view(`The First Room (#${FIRST_ROOM})`))).not.toBeNull();
    await searchAndChoose("Alice", `Alice #${ALICE}`);
    expect(giveLink(await view(`Alice (#${ALICE})`))).toBeNull();
  });
});
