import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALICE, CHATTERBOX, FIRST_ROOM, MERLIN, MOCK_PASSWORD, PET, ROCK, ROOM, type MockServer } from "../../mock/server";
import type { ObjectInfo, Prototype, Value } from "../../moot";
import { make, mockServer, sent, withoutRoutes } from "../../test/helpers";
import { CreateForm, keptProps, prototypeOf } from "./CreateForm";

/** Builds a `Prototype` from the mock server's object view, matching Create from this. */
function prototype(server: MockServer, id: number): Prototype {
  const [status, info] = server.handle("GET", new URL(`http://mock/api/objects/${id}`), undefined);
  if (status !== 200) throw new Error(`no #${id}`);
  return prototypeOf(info as ObjectInfo);
}

/** Returns prototype `id` from the mock gallery response. */
function listed(server: MockServer, id: number): Prototype {
  const [, found] = server.handle("GET", new URL("http://mock/api/gallery"), undefined);
  return (found as Prototype[]).find((p) => p.id === id)!;
}

/**
 * Renders `CreateForm` for prototype `id`.
 * Uses the gallery entry for `CHATTERBOX` because mock object views omit `name` from `props`.
 */
function open(server: MockServer, id: number, onCreated = vi.fn(), onCancel = vi.fn()) {
  const made = id === CHATTERBOX ? listed(server, id) : prototype(server, id);
  render(<CreateForm prototype={made} onCancel={onCancel} onCreated={onCreated} />);
  return screen.getByRole("form", { name: `New ${made.name}` });
}

/** Returns the form input matching `name`. */
const field = (form: HTMLElement, name: string) => within(form).getByLabelText(name) as HTMLInputElement;

/** Returns the concatenated text referenced by `aria-describedby`. */
const description = (el: HTMLElement) =>
  (el.getAttribute("aria-describedby") ?? "")
    .split(" ")
    .map((id) => document.getElementById(id)?.textContent)
    .join(" ");

/** Clears and pastes `text` into `el` (avoids userEvent treating braces as key modifiers). */
async function fill(el: HTMLElement, text: string) {
  await userEvent.clear(el);
  await userEvent.paste(text);
}

describe("prototypeOf", () => {
  it("is an object as the gallery lists it: what it declares, with its defaults, in order", () => {
    const server = mockServer({ loggedIn: "alice" });
    for (const id of [PET, CHATTERBOX]) {
      const entry = listed(server, id);
      const { id: same, name, description: text, declared, owner } = prototype(server, id);
      expect({ id: same, name, description: text, declared, owner }).toEqual({
        id: entry.id,
        name: entry.name,
        description: entry.description,
        declared: entry.declared.filter((d) => d.name !== "name"), // Mock object views omit name from props.
        owner: entry.owner,
      });
    }
    expect(prototype(server, PET).declared.map((d) => [d.name, d.default])).toEqual([
      ["sound", "purrs"],
      ["story", ""],
      ["lives", 9],
      ["speed", 1.5],
      ["friendly", true],
      ["tricks", ["sit"]],
      ["treats", { fish: 5 }],
      ["home", { __obj__: FIRST_ROOM }],
    ]);
  });
});

describe("CreateForm", () => {
  it("has a field of the right kind for each declared type, its default filled in", async () => {
    const form = open(mockServer({ loggedIn: "alice" }), PET);
    const kinds = ["sound", "story", "lives", "speed", "friendly", "tricks", "treats", "home"].map((name) => {
      const el = field(form, name);
      return [name, el.tagName, el.type, el.type === "checkbox" ? el.checked : el.value];
    });
    expect(kinds).toEqual([
      ["sound", "INPUT", "text", "purrs"],
      ["story", "TEXTAREA", "textarea", ""],
      ["lives", "INPUT", "number", "9"],
      ["speed", "INPUT", "number", "1.5"],
      ["friendly", "INPUT", "checkbox", true],
      ["tricks", "TEXTAREA", "textarea", '["sit"]'],
      ["treats", "TEXTAREA", "textarea", '{"fish":5}'],
      ["home", "INPUT", "search", ""],
    ]);
    expect(field(form, "lives").step).toBe("1");
    expect(description(field(form, "lives"))).toBe("How many lives it has left.");
    // Default object references resolve their display name asynchronously.
    expect(await within(form).findByText("The First Room")).toBeDefined();
    expect(within(form).getByLabelText("In your inventory")).toHaveProperty("checked", true);
    expect(within(form).getByRole("heading", { name: "New Generic Pet" })).toBeDefined();
    expect(within(form).getByText("A small animal, which follows whoever feeds it.")).toBeDefined();
  });

  it("sends each changed field as a value of its type", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const onCreated = vi.fn();
    const form = open(server, PET, onCreated);
    await userEvent.type(field(form, "Name"), "Tibbles");
    await userEvent.click(within(form).getByLabelText("Here, in this room"));
    await fill(field(form, "sound"), "mews");
    await userEvent.type(field(form, "story"), "Found in a box.{Enter}Never left.");
    await fill(field(form, "lives"), "8");
    await fill(field(form, "speed"), "2.25");
    await userEvent.click(field(form, "friendly"));
    await fill(field(form, "tricks"), '["sit", "roll over"]');
    await fill(field(form, "treats"), '{"fish": 2, "mice": 5}');
    await userEvent.type(field(form, "home"), "rock");
    const found = await within(form).findByRole("list", { name: "Objects found for home" });
    await userEvent.click(within(found).getByRole("button", { name: `a grey rock #${ROCK}` }));
    await userEvent.click(within(form).getByRole("button", { name: "Create" }));

    await waitFor(() => expect(onCreated).toHaveBeenCalledOnce());
    expect(sent(server, "POST", "/api/objects").map((r) => r.body)).toEqual([
      {
        parent: PET,
        name: "Tibbles",
        where: "here",
        props: {
          sound: "mews",
          story: "Found in a box.\nNever left.",
          lives: 8,
          speed: 2.25,
          friendly: false,
          tricks: ["sit", "roll over"],
          treats: { fish: 2, mice: 5 },
          home: { __obj__: ROCK },
        },
      },
    ]);
    const [info, where] = onCreated.mock.calls[0];
    expect(info).toMatchObject({ name: "Tibbles", parent: { id: PET }, location: { id: FIRST_ROOM } });
    expect(where).toBe("here");
  });

  it("can make a thing nowhere, as an exit is, with no location at all", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const onCreated = vi.fn();
    const form = open(server, PET, onCreated);
    await userEvent.type(field(form, "Name"), "Trapdoor");
    await userEvent.click(within(form).getByLabelText("Nowhere, like an exit"));
    await userEvent.click(within(form).getByRole("button", { name: "Create" }));

    await waitFor(() => expect(onCreated).toHaveBeenCalledOnce());
    expect(sent(server, "POST", "/api/objects").map((r) => r.body)).toEqual([
      { parent: PET, name: "Trapdoor", where: "nowhere" },
    ]);
    const [info, where] = onCreated.mock.calls[0];
    expect(info).toMatchObject({ name: "Trapdoor", location: null });
    expect(where).toBe("nowhere");
  });

  it("makes a room nowhere, offering no other place, from the generic room and from what is made from it", async () => {
    // Rooms start nowhere rather than in inventory or a room, matching `@create from`.
    const server = mockServer({ loggedIn: "alice" });
    const onCreated = vi.fn();
    expect(prototype(server, ROOM).room).toBe(true);
    expect(prototype(server, ROCK).room).toBe(false);
    const form = open(server, ROOM, onCreated);
    expect(within(form).queryByRole("radio")).toBeNull();
    expect(within(form).queryByRole("group", { name: "Where" })).toBeNull();
    expect(within(form).getByText("Nowhere. A room starts nowhere, until an exit leads to it.")).toBeDefined();
    await userEvent.type(field(form, "Name"), "The Far Shore");
    await userEvent.click(within(form).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(onCreated).toHaveBeenCalledOnce());
    expect(sent(server, "POST", "/api/objects").map((r) => r.body)).toEqual([
      { parent: ROOM, name: "The Far Shore", where: "nowhere" },
    ]);
    const [info, where] = onCreated.mock.calls[0];
    expect(info).toMatchObject({ name: "The Far Shore", location: null, room: true });
    expect(where).toBe("nowhere");
  });

  it("takes a declared name as the form's own Name, and has no second field for it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const form = open(server, CHATTERBOX);
    expect(within(form).queryByLabelText("name")).toBeNull();
    expect(description(field(form, "Name"))).toBe("What everyone calls it, such as a brass lamp.");
    expect(field(form, "description")).toHaveProperty("value", ""); // Declared without a default.
    await userEvent.type(field(form, "Name"), "Polly");
    await userEvent.type(field(form, "description"), "A grey parrot.");
    await userEvent.click(within(form).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(sent(server, "POST", "/api/objects")).toHaveLength(1));
    expect(sent(server, "POST", "/api/objects")[0].body).toEqual({
      parent: CHATTERBOX,
      name: "Polly",
      where: "inventory",
      props: { description: "A grey parrot." },
    });
  });

  it("sends only what was changed, so that the rest is inherited", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const form = open(server, CHATTERBOX);
    await userEvent.type(field(form, "Name"), "Polly");
    await fill(field(form, "replies"), '{ "hello" : "Hello to you too." }'); // Same value as default, reformatted.
    await userEvent.click(within(form).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(sent(server, "POST", "/api/objects")).toHaveLength(1));
    expect(sent(server, "POST", "/api/objects")[0].body).toEqual({
      parent: CHATTERBOX,
      name: "Polly",
      where: "inventory",
    });
  });

  it("checks the values before it sends them, JSON as it is typed", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const form = open(server, PET);
    await fill(field(form, "treats"), '{"fish": 5,');
    expect(within(form).getByRole("alert").textContent).toMatch(/^That is not JSON/);
    expect(field(form, "treats").getAttribute("aria-invalid")).toBe("true");
    await fill(field(form, "lives"), "2.5");
    await userEvent.click(within(form).getByRole("button", { name: "Create" }));
    expect(
      within(form)
        .getAllByRole("alert")
        .map((a) => a.textContent),
    ).toEqual([
      "Give it a name.",
      "That is not a whole number, such as 3.",
      'That is not JSON. A string needs quotes, such as "like this". An object is {"__obj__": 12}.',
      "Not made yet. Fix what is marked.",
    ]);
    expect(sent(server, "POST", "/api/objects")).toHaveLength(0);

    await userEvent.type(field(form, "Name"), "Tibbles");
    await fill(field(form, "lives"), "3");
    await fill(field(form, "treats"), "[]");
    expect(within(form).getAllByRole("alert")[0].textContent).toMatch(/^That is not a dict/);
    await fill(field(form, "treats"), '{"fish": 5}');
    await userEvent.click(within(form).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(sent(server, "POST", "/api/objects")).toHaveLength(1));
    expect(sent(server, "POST", "/api/objects")[0].body).toMatchObject({ props: { lives: 3 } });
  });

  it("says why the server would not make it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const form = open(server, PET);
    server.obj(PET).fertile = false; // Made infertile concurrently by Merlin.
    await userEvent.type(field(form, "Name"), "Tibbles{Enter}");
    expect((await within(form).findByRole("alert")).textContent).toBe(
      "Not made: You can't make things from Generic Pet.",
    );
  });

  it("goes back to what it makes things from, by its link or Cancel", async () => {
    const onCancel = vi.fn();
    const form = open(mockServer({ loggedIn: "alice" }), PET, vi.fn(), onCancel);
    await userEvent.click(within(form).getByRole("button", { name: "Back to Generic Pet" }));
    await userEvent.click(within(form).getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalledTimes(2);
  });
});

describe("CreateForm, what stays someone else's on the copy", () => {
  /**
   * Creates Bob's notice board with mixed property permissions: `notes` and `tally` lack `c`
   * (stay Bob's on copies), `open` has `w` (writable by anyone), and `title` has `c`.
   */
  function board(server: MockServer) {
    const bob = server.makePlayer("bob", "Bob", MOCK_PASSWORD).player;
    const id = make(server, { parent: PET, name: "a notice board", where: "inventory" }).id;
    const o = server.obj(id);
    o.owner = bob;
    o.fertile = true;
    const own = (value: Value, perms: string) => ({ value, owner: bob, perms, defines: true });
    Object.assign(o.props, { notes: own([], "r"), tally: own(0, ""), open: own(true, "rw"), title: own("", "rc") });
    return { id, bob };
  }

  /** Renders `CreateForm` for `id` with `keptProps` computed for `viewer`. */
  function openKept(server: MockServer, id: number, viewer: number) {
    const [, info] = server.handle("GET", new URL(`http://mock/api/objects/${id}`), undefined);
    const view = info as ObjectInfo;
    const kept = keptProps(view.props, viewer);
    render(<CreateForm prototype={prototypeOf(view)} kept={kept} onCancel={vi.fn()} onCreated={vi.fn()} />);
    return screen.getByRole("form", { name: `New ${view.name}` });
  }

  it("keeps the properties without c or w of owners other than the viewer", () => {
    const server = mockServer({ loggedIn: "alice" });
    const { id, bob } = board(server);
    const [, info] = server.handle("GET", new URL(`http://mock/api/objects/${id}`), undefined);
    const props = (info as ObjectInfo).props;
    const kept = (viewer: number) => keptProps(props, viewer).filter((p) => p.owner.id !== MERLIN).map((p) => p.name);
    expect(kept(ALICE).sort()).toEqual(["notes", "tally"]);
    expect(kept(bob)).toEqual([]);
  });

  it("names them above Create, with whose they stay, and no wizard's", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { id, bob } = board(server);
    const form = openKept(server, id, ALICE);
    const note = await within(form).findByRole("note");
    expect(note.textContent).toBe(
      "The values of notes and tally stay Bob's on your copy. Only Bob and wizards can change them.",
    );
    expect(within(note).getAllByText(/^(notes|tally)$/).map((c) => c.tagName)).toEqual(["CODE", "CODE"]);
    // Note appears before the Create button so the builder sees it before submitting.
    const create = within(form).getByRole("button", { name: "Create" });
    expect(note.compareDocumentPosition(create) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Merlin's inherited properties are omitted because wizard checks resolve via owner views.
    expect(sent(server, "GET", `/api/objects/${MERLIN}`).length).toBeGreaterThan(0);
    expect(sent(server, "GET", `/api/objects/${bob}`).length).toBeGreaterThan(0);
  });

  it("says one alone as one, and each owner's in a line of its own", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { id } = board(server);
    const carol = server.makePlayer("carol", "Carol", MOCK_PASSWORD).player;
    const o = server.obj(id);
    delete o.props.tally;
    o.props.ledger = { value: {}, owner: carol, perms: "r", defines: true };
    o.props.mine = { value: 1, owner: ALICE, perms: "r", defines: true }; // Owned by viewer.
    const note = await within(openKept(server, id, ALICE)).findByRole("note");
    await waitFor(() => expect(within(note).getAllByRole("paragraph")).toHaveLength(2));
    expect(within(note).getAllByRole("paragraph").map((p) => p.textContent)).toEqual([
      "The value of notes stays Bob's on your copy. Only Bob and wizards can change it.",
      "The value of ledger stays Carol's on your copy. Only Carol and wizards can change it.",
    ]);
  });

  it("has no note for the prototype's owner, nor for a prototype whose owner is a wizard", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { id, bob } = board(server);
    const asked = () => sent(server, "GET", `/api/objects/${MERLIN}`).length;
    openKept(server, id, bob);
    await waitFor(() => expect(asked()).toBeGreaterThan(0));
    await new Promise((done) => setTimeout(done, 20));
    expect(screen.queryByRole("note")).toBeNull();
    cleanup();
    const before = asked();
    openKept(server, PET, ALICE);
    await waitFor(() => expect(asked()).toBeGreaterThan(before));
    await new Promise((done) => setTimeout(done, 20));
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("names an owner whose view it can't have, to be safe", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { id, bob } = board(server);
    withoutRoutes(server, new RegExp(`^/api/objects/${bob}$`));
    const note = await within(openKept(server, id, ALICE)).findByRole("note");
    expect(note.textContent).toMatch(/^The values of notes and tally stay Bob's on your copy\./);
  });
});
