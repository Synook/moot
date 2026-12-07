// Tests for moving objects, exit connections, room exits, sticky object header, and browser history sync.

import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it, vi } from "vitest";
import {
  ALICE,
  CONNECT_HOW,
  exitsNotWritten,
  FIRST_ROOM,
  MERLIN,
  PET,
  PLAYER,
  ROCK,
  ROOM,
  THING,
  type MockServer,
} from "../../mock/server";
import type { Me, ObjId } from "../../moot";
import {
  cssRule,
  cssRules,
  make,
  mockServer,
  openAt,
  recycleIn,
  searchAndChoose,
  sent,
  unfoldInherited,
} from "../../test/helpers";
import { ObjectBrowser } from "./ObjectBrowser";
import { EXITS_HINT } from "./ObjectControls";
import styles from "./ObjectBrowser.module.css";

const alice: Me = { login: "alice", player: ALICE, name: "Alice" };
const merlin: Me = { login: "merlin", player: MERLIN, name: "Merlin" };

/** Raw CSS of `ObjectBrowser.module.css` (jsdom tests do not load CSS modules). */
let css = "";
beforeAll(async () => {
  const fs = "node:fs"; // Available in Vitest's Node runner, omitted from browser app types.
  const { readFileSync } = (await import(/* @vite-ignore */ fs)) as {
    readFileSync: (path: string, encoding: "utf8") => string;
  };
  const here = (import.meta as unknown as { dirname: string }).dirname;
  css = readFileSync(`${here}/ObjectBrowser.module.css`, "utf8");
});

const view = (name: string) => screen.findByRole("article", { name });
const fact = (article: HTMLElement, name: string) =>
  within(article).getByText(name, { selector: "dt" }).nextElementSibling as HTMLElement;
const posts = (server: MockServer, path: string) => sent(server, "POST", path).map((r) => r.body);

/** Creates Alice's pet in the first room and opens it in `ObjectBrowser`. */
async function showPet(server: MockServer) {
  const pet = make(server, { parent: PET, name: "Tibbles", where: "here" });
  render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
  await userEvent.click(await screen.findByRole("button", { name: `#${pet.id} Tibbles` }));
  return { pet, article: await view(`Tibbles (#${pet.id})`) };
}

/** Returns the inline "move" button in the Location row, if present. */
const moveLink = (article: HTMLElement) =>
  within(fact(article, "Location")).queryByRole("button", { name: /^Move / });

/** Opens the Move form, selects destination `where` (and optional `into` picker target), and submits. */
async function moveTo(article: HTMLElement, where: string, into?: string) {
  await userEvent.click(moveLink(article)!);
  const form = within(article).getByRole("form", { name: /^Move / });
  await userEvent.click(within(form).getByRole("radio", { name: where }));
  if (into !== undefined) await userEvent.type(within(form).getByLabelText("Into"), `${into}{Enter}`);
  await userEvent.click(within(form).getByRole("button", { name: "Move" }));
  return form;
}

describe("ObjectBrowser, moving things", () => {
  it("moves what the player owns from move, after its Location, with POST .../move, and shows it there", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { pet, article } = await showPet(server);
    const path = `/api/objects/${pet.id}/move`;
    const entries = history.length;
    const link = moveLink(article)!;
    expect([link.textContent, link.getAttribute("aria-label")]).toEqual(["move", "Move Tibbles"]);
    expect(link.previousElementSibling?.textContent).toBe(`#${FIRST_ROOM} The First Room`);
    await userEvent.click(link);
    expect(moveLink(article)).toBeNull(); // Hidden while the form is open.
    const form = within(fact(article, "Location")).getByRole("form", { name: "Move Tibbles" });
    expect(within(form).getByRole("group", { name: "Move Tibbles to" })).toBeDefined();
    expect(
      within(form)
        .getAllByRole("radio")
        .map((r) => [(r.parentElement as HTMLElement).textContent, (r as HTMLInputElement).checked]),
    ).toEqual([
      ["In my inventory", true],
      ["Here, in this room", false],
      ["Nowhere", false],
      ["Somewhere else", false],
    ]);
    await userEvent.click(within(form).getByRole("button", { name: "Cancel" }));
    expect(within(article).queryByRole("form", { name: "Move Tibbles" })).toBeNull();

    await moveTo(article, "In my inventory");
    await waitFor(() => expect(fact(article, "Location").textContent).toBe(`#${ALICE} Alicemove`));
    expect(within(article).queryByRole("form", { name: "Move Tibbles" })).toBeNull();
    await moveTo(article, "Nowhere");
    await waitFor(() => expect(fact(article, "Location").textContent).toBe("nonemove"));
    await moveTo(article, "Here, in this room"); // Resolves player's current room from the server.
    await waitFor(() => expect(fact(article, "Location").textContent).toBe(`#${FIRST_ROOM} The First Roommove`));
    await moveTo(article, "Somewhere else", `#${ROCK}`);
    await waitFor(() => expect(fact(article, "Location").textContent).toBe(`#${ROCK} a grey rockmove`));
    expect(posts(server, path)).toEqual([{ to: ALICE }, { to: null }, { to: FIRST_ROOM }, { to: ROCK }]);
    expect(server.obj(pet.id).location).toBe(ROCK);
    // Uses the returned ObjectInfo snapshot directly without extra GET or history entries.
    expect(sent(server, "GET", `/api/objects/${pet.id}`)).toHaveLength(1);
    expect(history.length).toBe(entries);
  });

  it("says why it did not move, and sends nothing when no place is chosen", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { pet, article } = await showPet(server);
    const path = `/api/objects/${pet.id}/move`;
    let form = await moveTo(article, "Somewhere else");
    expect(within(form).getByRole("alert").textContent).toBe(
      "Not moved: choose where, by its name or #number.",
    );
    expect(posts(server, path)).toEqual([]);
    await userEvent.click(within(form).getByRole("button", { name: "Cancel" }));
    form = await moveTo(article, "Somewhere else", `#${pet.id}`);
    expect((await within(form).findByRole("alert")).textContent).toBe(
      `Not moved: #${pet.id} cannot be moved into #${pet.id}, which is inside it`,
    );
    expect(posts(server, path)).toEqual([{ to: pet.id }]);
    const here = within(fact(article, "Location")).getByRole("button", { name: `#${FIRST_ROOM} The First Room` });
    expect(here).toBeDefined();
  });

  it("offers move for what the viewer owns, or anything for a wizard, but not the player themself", async () => {
    mockServer({ loggedIn: "alice" });
    const { unmount } = render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    expect(moveLink(room)).toBeNull(); // Owned by Merlin.
    await userEvent.click(within(room).getAllByRole("button", { name: `#${ALICE} Alice` })[0]);
    expect(moveLink(await view(`Alice (#${ALICE})`))).toBeNull();
    unmount();
    openAt("/"); // Reset URL so the browser opens in the current room.
    mockServer({ loggedIn: "merlin" });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
    expect(moveLink(await view(`a grey rock (#${ROCK})`))).not.toBeNull();
    await searchAndChoose("Alice", `Alice #${ALICE}`);
    expect(moveLink(await view(`Alice (#${ALICE})`))).not.toBeNull();
  });
});

describe("ObjectBrowser, where an exit leads", () => {
  /** Opens the garden gate exit in `ObjectBrowser`. */
  async function showGate(server: MockServer, me: Me) {
    const gate = [...server.objects.values()].find((o) => o.name === "a garden gate")!;
    const garden = [...server.objects.values()].find((o) => o.name === "The Garden")!;
    render(<ObjectBrowser me={me} onOpenVerb={vi.fn()} />);
    await searchAndChoose("garden gate", `a garden gate #${gate.id}`);
    return { gate: gate.id, garden: garden.id, article: await view(`a garden gate (#${gate.id})`) };
  }

  it("says where an exit leads, from a room to another, and only of an exit", async () => {
    const server = mockServer({ loggedIn: "alice", roomEvents: true });
    const { garden, article } = await showGate(server, alice);
    const leads = fact(article, "Leads");
    expect(leads.textContent).toBe(`from #${FIRST_ROOM} The First Room to #${garden} The Garden`);
    expect(within(leads).queryByRole("button", { name: /^Change/ })).toBeNull(); // Owned by Merlin.
    await userEvent.click(within(leads).getByRole("button", { name: `#${garden} The Garden` }));
    expect(within(await view(`The Garden (#${garden})`)).queryByText("Leads")).toBeNull(); // Rooms have no Leads row.
  });

  it("connects it elsewhere with change: to a room, and from another, with POST .../connect", async () => {
    const server = mockServer({ loggedIn: "merlin", roomEvents: true });
    const { gate, garden, article } = await showGate(server, merlin);
    const path = `/api/objects/${gate}/connect`;
    const change = () =>
      userEvent.click(within(fact(article, "Leads")).getByRole("button", { name: "Change where a garden gate leads" }));
    await change();
    let form = within(article).getByRole("form", { name: "Where a garden gate leads" });
    expect(within(form).getByLabelText("From").closest("div")?.querySelector("p")?.textContent).toMatch(
      `#${FIRST_ROOM}`,
    );
    // Changing destination only omits `from` from the request.
    await userEvent.type(within(form).getByLabelText("To"), `#${FIRST_ROOM}{Enter}`);
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(fact(article, "Leads").textContent).toBe(
        `from #${FIRST_ROOM} The First Room to #${FIRST_ROOM} The First Roomchange`,
      ),
    );
    expect(within(article).queryByRole("form", { name: "Where a garden gate leads" })).toBeNull();
    // Changing both source and destination sends both fields.
    await change();
    form = within(article).getByRole("form", { name: "Where a garden gate leads" });
    await userEvent.type(within(form).getByLabelText("From"), `#${garden}{Enter}`);
    await userEvent.type(within(form).getByLabelText("To"), `#${garden}{Enter}`);
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(fact(article, "Leads").textContent).toBe(`from #${garden} The Garden to #${garden} The Gardenchange`),
    );
    expect(posts(server, path)).toEqual([{ to: FIRST_ROOM }, { from: garden, to: garden }]);
    expect(server.exits.get(FIRST_ROOM)).toEqual([]);
    expect(server.exits.get(garden)?.map((e) => e.id)).toEqual([gate + 1, gate]); // Existing return exit plus gate.
    // Server rejection displays an error and keeps the form open.
    await change();
    form = within(article).getByRole("form", { name: "Where a garden gate leads" });
    await userEvent.type(within(form).getByLabelText("To"), `#${ROCK}{Enter}`);
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    expect((await within(form).findByRole("alert")).textContent).toBe(
      `Not connected: A grey rock is not a room.`,
    );
  });
});

describe("ObjectBrowser, a room's exits", () => {
  const exitsOf = (article: HTMLElement) => within(article).getByRole("region", { name: "Exits" });
  /** Returns the `exits` row in the room's property table. */
  const exitsRow = (article: HTMLElement) =>
    within(within(article).getByRole("table")).getByRole("row", { name: /^exits/ });
  const gateOf = (server: MockServer) => [...server.objects.values()].find((o) => o.name === "a garden gate")!.id;
  const gardenOf = (server: MockServer) => [...server.objects.values()].find((o) => o.name === "The Garden")!.id;
  /** Returns the list element in the Exits section. */
  const listOf = (article: HTMLElement) => within(exitsOf(article)).getByRole("list", { name: /^Exits of / });
  /** Returns text content of each exit row, including visually hidden "leads to" / "leads nowhere yet" text. */
  const linesOf = (article: HTMLElement) =>
    within(listOf(article))
      .getAllByRole("listitem")
      .map((li) => li.textContent);

  /** Creates Alice's den room and an unconnected trapdoor exit, then opens the den. */
  async function showDen(server: MockServer) {
    const den = make(server, { parent: ROOM, name: "Alice's den", where: "nowhere" }).id;
    const door = make(server, { parent: server.exitPrototype(), name: "a trapdoor", where: "nowhere" }).id;
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await searchAndChoose("den", `Alice's den #${den}`);
    return { den, door, article: await view(`Alice's den (#${den})`) };
  }

  it("lists a room's exits to anyone, its row of them read only, changed by its owner or a wizard", async () => {
    const server = mockServer({ loggedIn: "alice", roomEvents: true });
    const gate = gateOf(server);
    const { unmount } = render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    let room = await view(`The First Room (#${FIRST_ROOM})`);
    let exits = exitsOf(room);
    // Exit names and destinations load asynchronously after the room view.
    await waitFor(() =>
      expect(linesOf(room)).toEqual([`#${gate} a garden gate→leads to #${gardenOf(server)} The Garden`]),
    );
    // Non-owners cannot add or remove exits.
    expect(within(exits).queryByRole("button", { name: /^Remove / })).toBeNull();
    expect(within(exits).queryByRole("button", { name: "Add exit…" })).toBeNull();
    await unfoldInherited(room); // `exits` is inherited from Generic Room.
    const row = exitsRow(room);
    expect(within(row).getByText(EXITS_HINT).textContent).toBe("Change these with each exit's From");
    expect(within(row).queryByRole("button", { name: /^(Edit|Open) exits/ })).toBeNull();
    expect(within(row).getByRole("button", { name: `#${gate} a garden gate` })).toBeDefined();
    // Server rejects direct PUT/DELETE writes to room `exits`.
    const props = new URL(`http://mock/api/objects/${FIRST_ROOM}/props/exits`);
    const refused = [403, { error: exitsNotWritten(`The First Room (#${FIRST_ROOM})`) }];
    expect(server.handle("PUT", props, { value: [] })).toEqual(refused);
    expect(server.handle("DELETE", props, undefined)).toEqual(refused);
    expect(exitsNotWritten("The First Room (#6)")).toBe(
      "You can't write the exits of The First Room (#6). Use its add_exit and remove_exit, or an exit's From in the client.",
    );
    unmount();

    // Wizards edit exits via ExitsSection; the property table row remains read-only.
    server.session = server.accounts.find((a) => a.login === "merlin")!;
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    room = await view(`The First Room (#${FIRST_ROOM})`);
    exits = exitsOf(room);
    expect(
      await within(exits).findByRole("button", { name: `Remove #${gate} a garden gate from the exits` }),
    ).toBeDefined();
    expect(within(exits).getByRole("button", { name: "Add exit…" })).toBeDefined();
    await unfoldInherited(room);
    expect(within(exitsRow(room)).queryByRole("button", { name: /^(Edit|Open) exits/ })).toBeNull();
    expect(within(exitsRow(room)).getByText(EXITS_HINT)).toBeDefined();
    // Non-rooms omit the Exits section.
    await searchAndChoose("garden gate", `a garden gate #${gate}`);
    expect(within(await view(`a garden gate (#${gate})`)).queryByRole("region", { name: "Exits" })).toBeNull();
  });

  it("lists the exits one to a line: the exit, where it leads, and Remove at its end for its owner", async () => {
    const server = mockServer({ loggedIn: "merlin", roomEvents: true });
    const gate = gateOf(server);
    const garden = gardenOf(server);
    // Create an exit from First Room with no destination yet.
    const door = make(server, { parent: server.exitPrototype(), name: "a trapdoor", where: "nowhere" }).id;
    const connect = server.handle("POST", new URL(`http://mock/api/objects/${door}/connect`), { from: FIRST_ROOM });
    expect(connect[0]).toBe(200);
    const { unmount } = render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    await waitFor(() =>
      expect(linesOf(room)).toEqual([
        `#${gate} a garden gate→leads to #${garden} The Garden`,
        `#${door} a trapdoor→leads nowhere yet`,
      ]),
    );
    expect(within(exitsOf(room)).getByText("The exits of The First Room and where each leads.")).toBeDefined();
    const list = listOf(room);
    expect(list.className).toBe(styles.lines);
    const [first, second] = within(list).getAllByRole("listitem");
    // Each exit row places the exit and destination chips in `.exitWay`, followed by the Remove button.
    for (const [line, exit, name] of [[first, gate, "a garden gate"], [second, door, "a trapdoor"]] as const) {
      expect(line.className).toBe(styles.exitLine);
      const way = line.firstElementChild as HTMLElement;
      expect(way.className).toBe(styles.exitWay);
      expect(within(way).getAllByRole("button")[0].textContent).toBe(`#${exit} ${name}`);
      const remove = within(line).getByRole("button", { name: `Remove #${exit} ${name} from the exits` });
      expect(line.lastElementChild).toBe(remove);
      expect(within(line).getAllByRole("button", { name: /^Remove / })).toHaveLength(1);
    }
    // Destination chip navigates to the target room; the visual arrow is aria-hidden.
    const to = within(first).getByRole("button", { name: `#${garden} The Garden` });
    expect(first.firstElementChild!.contains(to)).toBe(true);
    const arrow = first.querySelector(`.${styles.arrow}`)!;
    expect([arrow.textContent, arrow.getAttribute("aria-hidden")]).toEqual(["→", "true"]);
    expect(within(second).queryByRole("button", { name: /The Garden/ })).toBeNull();
    // Each exit fetches its `destination` once per room load.
    const views = sent(server, "GET", `/api/objects/${FIRST_ROOM}`).length;
    expect(sent(server, "GET", `/api/objects/${gate}/props/destination`)).toHaveLength(views);
    expect(sent(server, "GET", `/api/objects/${door}/props/destination`)).toHaveLength(views);

    // Removing the trapdoor disconnects it from the room while keeping the gate.
    await userEvent.click(within(second).getByRole("button", { name: /^Remove / }));
    await waitFor(() => expect(linesOf(room)).toEqual([`#${gate} a garden gate→leads to #${garden} The Garden`]));
    expect(posts(server, `/api/objects/${door}/connect`)).toEqual([{ from: null }]);
    expect(server.exits.get(FIRST_ROOM)?.map((e) => e.id)).toEqual([gate]);
    unmount();

    // Non-owners see exits and destinations without Remove buttons.
    server.session = server.accounts.find((a) => a.login === "alice")!;
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const hers = await view(`The First Room (#${FIRST_ROOM})`);
    await waitFor(() => expect(linesOf(hers)).toEqual([`#${gate} a garden gate→leads to #${garden} The Garden`]));
    expect(within(exitsOf(hers)).queryByRole("button", { name: /^Remove / })).toBeNull();
    expect(within(listOf(hers)).getByRole("listitem").lastElementChild?.className).toBe(styles.exitWay);
    // Clicking a destination chip navigates to that room.
    await userEvent.click(within(listOf(hers)).getByRole("button", { name: `#${garden} The Garden` }));
    await view(`The Garden (#${garden})`);
  });

  it("asks where each leads again as the room is shown again, and says nothing where it can't read it", async () => {
    const server = mockServer({ loggedIn: "alice", roomEvents: true });
    const gate = gateOf(server);
    const garden = gardenOf(server);
    // Add an exit with an unreadable destination (omitted by the server) and the rock, which has no destination property.
    const door = make(server, { parent: server.exitPrototype(), name: "a hidden door", where: "nowhere" }).id;
    server.exits.get(FIRST_ROOM)!.push(
      { direction: "secret", id: door, to: garden },
      { direction: "rock", id: ROCK, to: null },
    );
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) =>
      url.pathname === `/api/objects/${door}/props/destination`
        ? [200, { ...(handle(method, url, body)[1] as object), value: undefined, readable: false }]
        : handle(method, url, body),
    );
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    // Unreadable and missing destinations are omitted.
    await waitFor(() =>
      expect(linesOf(room)).toEqual([
        `#${gate} a garden gate→leads to #${garden} The Garden`,
        `#${door} a hidden door`,
        `#${ROCK} a grey rock`,
      ]),
    );
    expect(sent(server, "GET", `/api/objects/${ROCK}/props/destination`).length).toBeGreaterThan(0);
    // Changing the destination on the server updates after clicking Refresh.
    server.obj(gate).props.destination!.value = { __obj__: FIRST_ROOM };
    const asked = sent(server, "GET", `/api/objects/${gate}/props/destination`).length;
    await userEvent.click(within(room).getByRole("button", { name: /^Refresh / }));
    await waitFor(() =>
      expect(linesOf(room)[0]).toBe(`#${gate} a garden gate→leads to #${FIRST_ROOM} The First Room`),
    );
    expect(sent(server, "GET", `/api/objects/${gate}/props/destination`)).toHaveLength(asked + 1);
  });

  // jsdom does not run CSS layout, so check the stylesheet rules directly (verified visually in Chromium).
  it("keeps Remove on its exit's line, where it leads going under the exit where the line is narrow", () => {
    // Gap between exit rows exceeds the wrap gap inside a single exit.
    const lines = cssRules(css).find((r) => r.selector === ".lines")!.declarations;
    expect(lines).toMatchObject({ display: "grid", gap: "0.35rem", "min-width": "0" });
    // Exit chip and destination wrap together, while the Remove button never wraps or shrinks.
    const line = cssRule(css, ".exitLine");
    expect(line).toMatchObject({ display: "flex", "align-items": "center", "min-width": "0" });
    expect(line["flex-wrap"]).toBeUndefined();
    expect(cssRule(css, ".exitLine > :global(.icon-button)")).toEqual({ flex: "none" });
    expect(cssRule(css, ".exitWay")).toMatchObject({
      display: "flex",
      flex: "1 1 auto",
      "flex-wrap": "wrap",
      gap: "0 0.4rem",
      "min-width": "0",
    });
    // Constrain each item to the row width so long names truncate with ellipsis instead of overflowing.
    expect(cssRule(css, ".exitWay > *")).toEqual({ "min-width": "0", "max-width": "100%" });
    // Place the fold toggle on its own line beneath the exit list.
    expect(cssRule(css, ".chipRow > .lines")).toEqual({ "flex-basis": "100%" });
    // Wrapping relies purely on flex layout with no media or container queries.
    const queried = [...css.matchAll(/@(?:media|container)[^{]*\{([\s\S]*?)\n\}/g)].map((m) => m[1]);
    expect(queried.length).toBeGreaterThan(0);
    for (const body of queried) expect(body).not.toMatch(/\.(lines|exitLine|exitWay|exitTo|arrow)\b/);
  });

  it("adds an exit with Add exit…, which leads it out of the room, and Remove leads it out of none", async () => {
    const server = mockServer({ loggedIn: "alice", roomEvents: true });
    const { den, door, article } = await showDen(server);
    const path = `/api/objects/${door}/connect`;
    expect(within(exitsOf(article)).getByText("None.")).toBeDefined();
    await userEvent.click(within(exitsOf(article)).getByRole("button", { name: "Add exit…" }));
    await userEvent.type(within(exitsOf(article)).getByLabelText("Add an exit"), `#${door}{Enter}`);
    const list = await within(exitsOf(article)).findByRole("list", { name: "Exits of Alice's den" });
    expect(list.textContent).toMatch(`#${door}`);
    expect(posts(server, path)).toEqual([{ from: den }]);
    expect(server.exits.get(den)).toEqual([{ direction: "a trapdoor", id: door, to: null }]);
    expect(within(exitsOf(article)).queryByLabelText("Add an exit")).toBeNull();
    expect(server.obj(door).props.source?.value).toEqual({ __obj__: den });

    await userEvent.click(within(exitsOf(article)).getByRole("button", { name: /^Remove #\d+ .*from the exits$/ }));
    await waitFor(() => expect(within(exitsOf(article)).getByText("None.")).toBeDefined());
    expect(posts(server, path)).toEqual([{ from: den }, { from: null }]);
    expect(server.exits.get(den)).toEqual([]);
    expect(server.obj(door).props.source?.value).toBeNull();
  });

  it("says why not: an exit that is not hers, one there already, or not an exit at all", async () => {
    const server = mockServer({ loggedIn: "alice", roomEvents: true });
    const gate = gateOf(server);
    const { den, door, article } = await showDen(server);
    const add = async (what: ObjId) => {
      const box = within(exitsOf(article)).queryByLabelText("Add an exit");
      if (!box) await userEvent.click(within(exitsOf(article)).getByRole("button", { name: "Add exit…" }));
      await userEvent.type(within(exitsOf(article)).getByLabelText("Add an exit"), `#${what}{Enter}`);
    };
    await add(gate);
    expect((await within(exitsOf(article)).findByRole("alert")).textContent).toBe(
      `Not added: You can't add a garden gate to Alice's den. It isn't yours.`,
    );
    await add(ROCK);
    await waitFor(() =>
      expect(within(exitsOf(article)).getByRole("alert").textContent).toBe(
        `Not added: #${ROCK} is not an exit: it has no verb connect`,
      ),
    );
    await add(door);
    await within(exitsOf(article)).findByRole("list", { name: "Exits of Alice's den" });
    await add(door);
    expect(within(exitsOf(article)).getByRole("alert").textContent).toBe(`#${door} leads out of Alice's den already.`);
    expect(posts(server, `/api/objects/${door}/connect`)).toEqual([{ from: den }]);
    // Transferring the room away prevents Alice from removing its exits.
    server.obj(den).owner = MERLIN;
    await userEvent.click(within(exitsOf(article)).getByRole("button", { name: /^Remove #\d+ .*from the exits$/ }));
    expect((await within(exitsOf(article)).findByRole("alert")).textContent).toBe(
      `Not removed: You can't change the exits of Alice's den. It isn't yours.`,
    );
    expect(server.exits.get(den)?.map((e) => e.id)).toEqual([door]);
  });

  it("is connected as the server connects: from a room alone, to a room alone, from none, or both", () => {
    const server = mockServer({ loggedIn: "merlin", roomEvents: true });
    const gate = gateOf(server);
    const garden = [...server.objects.values()].find((o) => o.name === "The Garden")!.id;
    const connect = (body: object) => server.handle("POST", new URL(`http://mock/api/objects/${gate}/connect`), body);
    const where = () => [server.obj(gate).props.source?.value, server.obj(gate).props.destination?.value];
    expect(connect({})).toEqual([400, { error: CONNECT_HOW }]);
    expect(connect({ from: garden })[0]).toBe(200); // change source only
    expect(where()).toEqual([{ __obj__: garden }, { __obj__: garden }]);
    expect(server.exits.get(FIRST_ROOM)).toEqual([]);
    expect(connect({ to: FIRST_ROOM })[0]).toBe(200); // change destination only
    expect(where()).toEqual([{ __obj__: garden }, { __obj__: FIRST_ROOM }]);
    expect(connect({ from: null })[0]).toBe(200); // detach source, keeping destination
    expect(where()).toEqual([null, { __obj__: FIRST_ROOM }]);
    expect(server.exits.get(garden)?.map((e) => e.id)).toEqual([gate + 1]); // only the return exit remains
    expect(connect({ from: FIRST_ROOM, to: garden })[0]).toBe(200);
    expect(server.exits.get(FIRST_ROOM)).toEqual([{ direction: "north", id: gate, to: garden }]);
    expect(connect({ from: null, to: garden })).toEqual([400, { error: CONNECT_HOW }]);
    // Duplicate exit directions from the same room are rejected.
    const twin = make(server, { parent: server.exitPrototype(), name: "a twin", where: "nowhere" }).id;
    server.obj(twin).props.direction = { ...server.obj(gate).props.direction };
    expect(server.handle("POST", new URL(`http://mock/api/objects/${twin}/connect`), { from: FIRST_ROOM })).toEqual([
      400,
      { error: `There is already an exit north from The First Room.` },
    ]);

    // Alice can connect her own exit from the public First Room, but not from Merlin's garden or using Merlin's gate.
    server.session = server.accounts.find((a) => a.login === "alice")!;
    const door = make(server, { parent: server.exitPrototype(), name: "a trapdoor", where: "nowhere" }).id;
    const by = (exit: ObjId, body: object) =>
      server.handle("POST", new URL(`http://mock/api/objects/${exit}/connect`), body);
    expect(by(door, { from: garden })).toEqual([
      403,
      { error: `You can't dig from The Garden. It isn't yours.` },
    ]);
    expect(by(door, { from: FIRST_ROOM })[0]).toBe(200);
    expect(by(gate, { from: FIRST_ROOM })).toEqual([
      403,
      { error: `You can't add a garden gate to The First Room. It isn't yours.` },
    ]);
    expect(by(door, { from: null })).toEqual([
      403,
      { error: `You can't change the exits of The First Room. It isn't yours.` },
    ]);
  });
});

describe("ObjectBrowser, as the view scrolls", () => {
  it("keeps the header, Back, Refresh, Recycle and the links to its sections, at the top of the view", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { article } = await showPet(server);
    const header = article.querySelector("header") as HTMLElement;
    expect(header.className).toBe(styles.objectHead);
    // Header layout: Back arrow before heading, Refresh and "…" menu on the same row; move and parent controls stay in the facts section.
    const title = header.querySelector(`.${styles.headTitle}`) as HTMLElement;
    const name = within(title).getByRole("heading", { level: 2 });
    const back = within(title).getByRole("button", { name: "Back" });
    expect(back.nextElementSibling).toBe(name);
    expect([back.querySelector("svg")?.dataset.icon, back.textContent]).toEqual(["back", ""]);
    const row = header.querySelector(`.${styles.headButtons}`) as HTMLElement;
    expect(title.nextElementSibling).toBe(row);
    expect(
      within(row)
        .getAllByRole("button")
        .map((b) => [b.getAttribute("aria-label"), b.querySelector("svg")?.dataset.icon]),
    ).toEqual([
      [expect.stringMatching(/^Refresh ./), "refresh"], // scoped to the object name to distinguish from other panes' Refresh buttons
      ["More actions", "more"],
    ]);
    expect(within(header).queryByRole("button", { name: /^Move/ })).toBeNull();
    expect(within(header).queryByRole("button", { name: /parent/i })).toBeNull();
    expect(header.contains(await recycleIn(article))).toBe(true);
    // Section links sit at the bottom of the sticky header; "Create from this" scrolls beneath it.
    const sections = within(header).getByRole("navigation", { name: "Sections" });
    expect(header.lastElementChild).toBe(sections);
    const create = within(article).getByRole("button", { name: "Create from this" });
    expect([header.contains(create), header.nextElementSibling?.contains(create)]).toEqual([false, true]);
    // Header stays sticky over scrolled content, below the search popover.
    const rule = (selector: string): Record<string, string> => {
      const at = css.indexOf(`\n${selector} {`);
      if (at < 0) throw new Error(`no rule for ${selector}`);
      const body = css.slice(css.indexOf("{", at) + 1, css.indexOf("}", at));
      return Object.fromEntries(
        body
          .split(";")
          .map((d) => d.trim())
          .filter(Boolean)
          .map((d) => [d.slice(0, d.indexOf(":")).trim(), d.slice(d.indexOf(":") + 1).trim()]),
      );
    };
    const head = rule(".objectHead");
    expect(head).toMatchObject({ position: "sticky", top: "-0.75rem", background: "var(--bg)" });
    expect(Number(head["z-index"])).toBeLessThan(Number(rule(".popover")["z-index"]));
    expect(rule(".view")).toMatchObject({ "overflow-y": "auto" }); // scroll container for sticky header
    // Title wraps instead of pushing the action buttons onto a new line.
    expect(rule(".headTitle")).toMatchObject({ flex: "1 1 0", "min-width": "0" });
    expect(rule(".headButtons")).toMatchObject({ flex: "none" });
  });

  it("closes the menu behind … with Escape, or a click elsewhere, without recycling anything", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { pet, article } = await showPet(server);
    const more = within(article).getByRole("button", { name: "More actions" });
    await userEvent.click(more);
    expect(more.getAttribute("aria-expanded")).toBe("true");
    const menu = within(article).getByRole("group", { name: "More for Tibbles" });
    expect(menu.id).toBe(more.getAttribute("aria-controls"));
    await userEvent.keyboard("{Escape}");
    expect(within(article).queryByRole("group", { name: "More for Tibbles" })).toBeNull();
    expect(document.activeElement).toBe(more);
    await userEvent.click(more);
    await userEvent.click(within(article).getByRole("heading", { level: 2 }));
    expect(within(article).queryByRole("group", { name: "More for Tibbles" })).toBeNull();
    expect(sent(server, "DELETE", `/api/objects/${pet.id}`)).toEqual([]);
  });
});

describe("ObjectBrowser, in the browser's history", () => {
  /** Navigates browser history by `delta` and waits for the `popstate` event. */
  async function go(delta: number) {
    const there = new Promise<void>((done) => window.addEventListener("popstate", () => done(), { once: true }));
    await act(async () => {
      history.go(delta);
      await there;
    });
  }

  it("steps through the objects chosen with the browser's Back and Forward, and its own Back goes back too", async () => {
    mockServer({ loggedIn: "alice" });
    openAt("/?invite=garden-gate");
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    // Initial object replaces the entry the page opened with.
    const opened = history.length;
    await waitFor(() => expect(location.hash).toBe(`#${FIRST_ROOM}`));
    expect([history.state, location.search]).toEqual([{ object: FIRST_ROOM, trail: [] }, "?invite=garden-gate"]);
    await userEvent.click(screen.getByRole("button", { name: `#${ROCK} a grey rock` }));
    await view(`a grey rock (#${ROCK})`);
    await userEvent.click(screen.getAllByRole("button", { name: `#${THING} Generic Thing` })[0]);
    await view(`Generic Thing (#${THING})`);
    expect([history.length, location.hash, location.search]).toEqual([opened + 2, `#${THING}`, "?invite=garden-gate"]);
    expect(history.state).toEqual({ object: THING, trail: [FIRST_ROOM, ROCK] });

    await go(-1);
    await view(`a grey rock (#${ROCK})`);
    await go(1);
    await view(`Generic Thing (#${THING})`);
    // Refreshing does not push a history entry.
    await userEvent.click(screen.getByRole("button", { name: "Refresh Generic Thing" }));
    expect(history.length).toBe(opened + 2);
    // The pane's Back button delegates to `history.back()` when the previous entry belongs to this pane.
    const back = vi.spyOn(history, "back");
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    await view(`a grey rock (#${ROCK})`);
    expect(back).toHaveBeenCalledTimes(1);
    expect([location.hash, history.length]).toEqual([`#${ROCK}`, opened + 2]);
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    await view(`The First Room (#${FIRST_ROOM})`);
    expect(back).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("button", { name: "Back" })).toHaveProperty("disabled", true);
    await go(2);
    await view(`Generic Thing (#${THING})`);
    expect(screen.getByRole("button", { name: "Back" })).toHaveProperty("disabled", false);
  });

  it("shows what a #N typed into the address names, and the room for the page's own entry", async () => {
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    await userEvent.click(screen.getByRole("button", { name: `#${ROCK} a grey rock` }));
    await view(`a grey rock (#${ROCK})`);
    history.pushState(null, "", `#${PLAYER}`); // simulates typing a hash URL (null history state)
    history.pushState(null, "", `#${THING}`);
    await go(-1);
    await view(`Generic Player (#${PLAYER})`);
    expect(history.state).toEqual({ object: PLAYER, trail: [FIRST_ROOM, ROCK] });
    history.pushState(null, "", location.pathname); // URL without an object hash
    history.pushState(null, "", `#${THING}`);
    await go(-1);
    await view(`The First Room (#${FIRST_ROOM})`);
    expect(screen.getByRole("button", { name: "Back" })).toHaveProperty("disabled", true);
  });

  it("shows the object the address names at load, and where Back goes from it after a reload", async () => {
    mockServer({ loggedIn: "alice" });
    openAt(`/#${ROCK}`);
    const { unmount } = render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await view(`a grey rock (#${ROCK})`);
    expect(history.state).toEqual({ object: ROCK, trail: [] });
    expect(screen.getByRole("button", { name: "Back" })).toHaveProperty("disabled", true);
    unmount();
    history.replaceState({ object: THING, trail: [FIRST_ROOM, ROCK] }, "", `/#${THING}`);
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await view(`Generic Thing (#${THING})`);
    expect(screen.getByRole("button", { name: "Back" })).toHaveProperty("disabled", false);
    expect(history.state).toEqual({ object: THING, trail: [FIRST_ROOM, ROCK] });
  });
});
