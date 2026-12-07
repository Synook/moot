// Tests for ObjectBrowser gallery listing, search popover, filters (Mine, Can make from, Made from),
// CreateForm navigation, and ChangedEvent reloads.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import {
  ALICE,
  CHATTERBOX,
  FIRST_ROOM,
  MERLIN,
  MOCK_PASSWORD,
  PET,
  ROCK,
  ROOM,
  THING,
  type MockServer,
} from "../../mock/server";
import type { Me } from "../../moot";
import { chooseInGallery, make, mockServer, searchAndChoose, sent, withoutRoutes } from "../../test/helpers";
import { ObjectBrowser } from "./ObjectBrowser";
import { firstLine, GALLERY_FIRST, madeLabel } from "./ObjectList";

const alice: Me = { login: "alice", player: ALICE, name: "Alice" };
const merlin: Me = { login: "merlin", player: 2, name: "Merlin", wizard: true };

const view = (name: string | RegExp) => screen.findByRole("article", { name });
const room = () => view(`The First Room (#${FIRST_ROOM})`);
const box = () => screen.getByRole("combobox", { name: "Search objects" }) as HTMLInputElement;
const gallery = () => screen.findByRole("region", { name: "Gallery" });
const prototypes = () => screen.findByRole("listbox", { name: "Prototypes" });
const found = () => screen.findByRole("listbox", { name: "Objects found" });
const rows = (list: HTMLElement) =>
  within(list)
    .getAllByRole("option")
    .map((o) => o.textContent);
/** Returns IDs of listbox options currently marked `aria-selected="true"`. */
const highlighted = (list: HTMLElement) =>
  within(list)
    .getAllByRole("option")
    .filter((o) => o.getAttribute("aria-selected") === "true")
    .map((o) => o.id);
const toggle = (name: string) => within(screen.getByRole("group", { name: "Show only" })).getByRole("button", { name });
const results = () => screen.findByRole("region", { name: "Search results" });

/** Waits for the room view and clicks the search box to open the gallery popover. */
async function openGallery() {
  await room();
  await userEvent.click(box());
  return prototypes();
}

/** Selects a prototype from the gallery and opens its CreateForm. */
async function createFrom(name: string, id: number) {
  await chooseInGallery(`${name} #${id}`);
  const article = await view(`${name} (#${id})`);
  await userEvent.click(within(article).getByRole("button", { name: "Create from this" }));
  return screen.getByRole("form", { name: `New ${name}` });
}

/** Creates `count` fertile gallery prototypes with two-line descriptions. */
function offer(server: MockServer, count: number) {
  server.objectLimit = 100;
  for (let i = 0; i < count; i++) {
    const made = make(server, { parent: THING, name: `prototype ${i}`, where: "inventory" });
    const o = server.obj(made.id);
    o.fertile = true;
    o.props.gallery = { value: true, owner: ALICE, perms: "rc", defines: true };
    o.props.description = { value: `Number ${i}.\nAnd more.`, owner: ALICE, perms: "rc", defines: false };
  }
}

describe("The objects pane's gallery", () => {
  it("lists the gallery under the search box while nothing is searched for, the most made from first", async () => {
    const server = mockServer({ loggedIn: "alice" });
    make(server, { parent: PET, name: "Tibbles", where: "inventory" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const list = await openGallery();
    expect(rows(list)).toEqual([
      `Generic Pet #${PET}fertile1 madeA small animal, which follows whoever feeds it.`,
      `Generic Chatterbox #${CHATTERBOX}fertilenone made yetSomething that answers when it hears a word it knows.`,
    ]);
    // Options link to their badges and description via aria-describedby.
    const pet = within(list).getByRole("option", { name: `Generic Pet #${PET}` });
    expect(
      pet
        .getAttribute("aria-describedby")!
        .split(" ")
        .map((id) => document.getElementById(id)?.textContent),
    ).toEqual(["fertile1 made", "A small animal, which follows whoever feeds it."]);
    await userEvent.click(pet);
    expect(await view(`Generic Pet (#${PET})`)).toBeDefined();
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("lists a dozen until Show all, each with its description's first line, and stays open for it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    offer(server, 13);
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const list = await openGallery();
    expect(rows(list)).toHaveLength(GALLERY_FIRST);
    expect(within(list).getAllByRole("option")[2].textContent).toMatch(
      /^prototype 0 #\d+fertilenone made yetNumber 0\.$/,
    );
    await userEvent.click(screen.getByRole("button", { name: "Show all 15" }));
    expect(rows(list)).toHaveLength(15);
    expect(document.activeElement).toBe(box()); // Focus stays in search box for keyboard navigation.
    await userEvent.keyboard("{ArrowUp}"); // Wraps to the last expanded item.
    expect(highlighted(list)).toEqual([within(list).getAllByRole("option")[14].id]);
    await userEvent.click(screen.getByRole("button", { name: "Show fewer" }));
    expect(rows(list)).toHaveLength(GALLERY_FIRST);
  });

  it("says when the server has no gallery", async () => {
    const server = mockServer({ loggedIn: "alice" });
    withoutRoutes(server, /^\/api\/gallery$/);
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await openGallery();
    expect((await within(await gallery()).findByRole("alert")).textContent).toBe("This server has no gallery yet.");
  });

  it("is the pane's body while no object is shown, and what a search finds is listed there too", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ALICE).location = null;
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    expect((await screen.findByRole("alert")).textContent).toBe("You are nowhere, so there is no room to show.");
    // Gallery renders inline in the pane body when no object is loaded.
    const list = await prototypes();
    expect(document.activeElement).not.toBe(box());
    expect([box().getAttribute("aria-expanded"), box().getAttribute("aria-controls")]).toEqual(["true", list.id]);
    expect(highlighted(list)).toEqual([]); // No row highlighted before interacting with search.

    await userEvent.type(box(), "rock");
    expect(await within(await found()).findByRole("option", { name: `a grey rock #${ROCK}` })).toBeDefined();
    await userEvent.keyboard("{Escape}"); // Inline body listing stays open on Escape.
    expect(await found()).toBeDefined();
    await userEvent.clear(box());
    const again = await prototypes();
    await userEvent.keyboard("{ArrowDown}{ArrowDown}");
    expect(highlighted(again)).toEqual([
      within(again).getByRole("option", { name: `Generic Chatterbox #${CHATTERBOX}` }).id,
    ]);
    await userEvent.keyboard("{Enter}");
    await view(`Generic Chatterbox (#${CHATTERBOX})`);
    // Selecting an object switches to the object view and closes the listing.
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(box().getAttribute("aria-expanded")).toBe("false");
  });
});

describe("The objects pane's listing, under the search box", () => {
  it("opens while the box has the focus, or the player types, and Escape closes it, keeping what was typed", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const shown = await room();
    const search = box();
    expect(search.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("listbox")).toBeNull();
    // Listbox stays mounted (hidden) while closed so aria-controls remains valid.
    const controlled = document.getElementById(search.getAttribute("aria-controls")!);
    expect(controlled?.getAttribute("role")).toBe("listbox");
    expect(controlled?.closest("[hidden]")).not.toBeNull();

    await userEvent.click(search);
    expect(search.getAttribute("aria-expanded")).toBe("true");
    expect(await prototypes()).toBe(document.getElementById(search.getAttribute("aria-controls")!));
    await userEvent.type(search, "rock");
    expect(await within(await found()).findByRole("option", { name: `a grey rock #${ROCK}` })).toBeDefined();

    // Escape stops propagation while closing the popover, then bubbles once closed.
    const escaped = vi.fn();
    document.addEventListener("keydown", escaped);
    try {
      await userEvent.keyboard("{Escape}");
      expect(screen.queryByRole("listbox")).toBeNull();
      expect([search.value, search.getAttribute("aria-expanded")]).toEqual(["rock", "false"]);
      expect(escaped).not.toHaveBeenCalled();
      await userEvent.keyboard("{Escape}");
      expect(escaped).toHaveBeenCalledOnce();
    } finally {
      document.removeEventListener("keydown", escaped);
    }

    // Typing, refocusing, or pressing ArrowDown reopens cached results without re-fetching.
    await userEvent.type(search, " ");
    expect(await within(await found()).findByRole("option", { name: `a grey rock #${ROCK}` })).toBeDefined();
    await userEvent.keyboard("{Escape}");
    await userEvent.click(within(shown).getByRole("heading", { level: 2 }));
    expect(document.activeElement).not.toBe(search);
    await userEvent.click(search);
    expect(await within(await found()).findByRole("option", { name: `a grey rock #${ROCK}` })).toBeDefined();
    await userEvent.keyboard("{Escape}{ArrowDown}");
    expect(await found()).toBeDefined();
    expect(sent(server, "GET", "/api/objects?q=rock")).toHaveLength(1);
  });

  it("closes on a click elsewhere, on the focus leaving the search for the view, and on Here", async () => {
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await openGallery();
    const shown = await room();
    await userEvent.click(within(shown).getByRole("heading", { level: 2 }));
    expect(screen.queryByRole("listbox")).toBeNull();

    // Filter toggles belong to the search bar; tabbing across them keeps the popover open.
    await userEvent.click(toggle("Mine"));
    expect(await within(await found()).findByRole("option", { name: `Alice #${ALICE}` })).toBeDefined();
    await userEvent.click(box());
    await userEvent.tab(); // Here button
    await userEvent.tab(); // Can make from toggle
    await userEvent.tab(); // Mine toggle
    expect(document.activeElement).toBe(toggle("Mine"));
    await userEvent.tab(); // Made from… toggle
    expect(document.activeElement).toBe(toggle("Made from…"));
    expect(await found()).toBeDefined();
    await userEvent.tab(); // Refresh button inside object view (Back is disabled)
    expect(document.activeElement).toBe(within(shown).getByRole("button", { name: /^Refresh / }));
    expect(screen.queryByRole("listbox")).toBeNull();

    await userEvent.click(box());
    expect(await found()).toBeDefined();
    await userEvent.click(screen.getByRole("button", { name: "Here" }));
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("moves through the rows with the arrow keys, and chooses with Enter, as a command palette does", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const list = await openGallery();
    const search = box();
    const options = () => within(list).getAllByRole("option");
    // Row 0 is highlighted immediately on open.
    expect(highlighted(list)).toEqual([options()[0].id]);
    expect(search.getAttribute("aria-activedescendant")).toBe(options()[0].id);
    await userEvent.keyboard("{ArrowDown}");
    expect(highlighted(list)).toEqual([options()[1].id]);
    await userEvent.keyboard("{ArrowDown}"); // Wraps from last back to first.
    expect(highlighted(list)).toEqual([options()[0].id]);
    await userEvent.keyboard("{ArrowUp}");
    expect(highlighted(list)).toEqual([options()[1].id]);
    expect(search.getAttribute("aria-activedescendant")).toBe(options()[1].id);
    const chatterboxRow = within(list).getByRole("option", { name: `Generic Chatterbox #${CHATTERBOX}` });
    await userEvent.hover(chatterboxRow); // Hover also moves highlight.
    expect(highlighted(list)).toEqual([chatterboxRow.id]);
    await userEvent.keyboard("{ArrowDown}{ArrowUp}{Enter}");
    await view(`Generic Chatterbox (#${CHATTERBOX})`);
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(search.hasAttribute("aria-activedescendant")).toBe(false);
    expect(document.activeElement).toBe(search);

    // Search results highlight row 0 once results match the current query.
    await userEvent.type(search, "rock");
    const rock = await within(await found()).findByRole("option", { name: `a grey rock #${ROCK}` });
    await waitFor(() => expect(search.getAttribute("aria-activedescendant")).toBe(rock.id));
    await userEvent.keyboard("{Enter}");
    await view(`a grey rock (#${ROCK})`);

    // Typing a new query clears active highlight so Enter submits search instead of selecting stale results.
    await userEvent.type(search, "{Control>}a{/Control}chatter");
    expect(within(await found()).getByRole("option", { name: `a grey rock #${ROCK}` })).toBeDefined(); // Stale results stay visible while typing.
    expect(search.hasAttribute("aria-activedescendant")).toBe(false);
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(sent(server, "GET", "/api/objects?q=chatter").length).toBeGreaterThan(0));
    expect(screen.getByRole("article", { name: `a grey rock (#${ROCK})` })).toBeDefined();
    const chatterbox = await within(await found()).findByRole("option", { name: `Generic Chatterbox #${CHATTERBOX}` });
    await waitFor(() => expect(search.getAttribute("aria-activedescendant")).toBe(chatterbox.id));
    await userEvent.keyboard("{Enter}");
    await view(`Generic Chatterbox (#${CHATTERBOX})`);
  });

  it("opens over the object shown, which keeps its place: the listing does not push it down", async () => {
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const shown = await room();
    const body = shown.parentElement!; // Scrollable view container.
    expect(body.firstElementChild).toBe(shown);
    const before = [...body.children];

    for (const listing of [() => prototypes(), () => userEvent.type(box(), "rock").then(found)]) {
      await userEvent.click(box());
      const list = await listing();
      // Popover renders as a sibling of the scrollable view container so it does not push content down.
      expect(body.contains(list)).toBe(false);
      expect(body.parentElement!.contains(list)).toBe(true);
      expect([...body.children]).toEqual(before);
      expect(body.firstElementChild).toBe(shown);
    }
  });
});

describe("The objects pane's search", () => {
  it("narrows a search to what the player may make things from, or owns, and lists all they keep with no text", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await openGallery();
    expect(toggle("Mine").getAttribute("aria-pressed")).toBe("false");

    await userEvent.click(toggle("Mine"));
    expect(toggle("Mine").getAttribute("aria-pressed")).toBe("true");
    expect(screen.queryByRole("region", { name: "Gallery" })).toBeNull();
    const list = await found();
    await waitFor(() =>
      expect(rows(list)).toEqual([
        `Alice #${ALICE}in The First Room · owned by Alice`,
        `a lamp #${lamp.id}in Alice · owned by Alice`,
      ]),
    );
    expect(sent(server, "GET", "/api/objects?q=&filter=mine")).toHaveLength(1);

    await userEvent.click(toggle("Can make from"));
    await waitFor(() => expect(sent(server, "GET", "/api/objects?q=&filter=creatable&filter=mine")).toHaveLength(1));
    await userEvent.click(toggle("Mine"));
    await waitFor(() => expect(sent(server, "GET", "/api/objects?q=&filter=creatable")).toHaveLength(1));
    // Creatable filter keeps fertile prototypes and Alice's objects, excluding Merlin's rock.
    await waitFor(() => expect(within(list).getByRole("option", { name: `a lamp #${lamp.id}` })).toBeDefined());
    expect(within(list).queryByRole("option", { name: `a grey rock #${ROCK}` })).toBeNull();
    expect(within(list).getByRole("option", { name: `Generic Room #${ROOM}` }).textContent).toBe(
      `Generic Room #${ROOM}fertileowned by Merlin`,
    );

    await userEvent.type(box(), "lamp");
    await waitFor(() => expect(sent(server, "GET", "/api/objects?q=lamp&filter=creatable")).toHaveLength(1));
    await waitFor(() => expect(rows(list)).toEqual([`a lamp #${lamp.id}in Alice · owned by Alice`]));

    // Clearing all filters and query returns to the gallery.
    await userEvent.clear(box());
    await userEvent.click(toggle("Can make from"));
    expect(await prototypes()).toBeDefined();
    expect(screen.queryByRole("region", { name: "Search results" })).toBeNull();
  });

  it("says when a filter keeps nothing", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await room();
    await userEvent.type(box(), "zebra");
    expect(await within(await results()).findByText("Nothing is called that.")).toBeDefined();
  });
});

describe("The objects pane's Made from", () => {
  /** Returns the "Made from…" filter panel controlled by its toggle button. */
  const madeFrom = () => document.getElementById(toggle("Made from…").getAttribute("aria-controls")!)!;
  /** Returns sorted IDs of `ancestor` and all its descendants in the mock server. */
  const madeOf = (server: MockServer, ancestor: number) =>
    [...server.objects.keys()]
      .filter((id) => {
        for (let at: number | null = id; at !== null; at = server.obj(at).parent) if (at === ancestor) return true;
        return false;
      })
      .sort((a, b) => a - b);
  /** Returns the active "Made from" filter chip label, or null when unset. */
  const chip = () => {
    const button = toggle("Made from…");
    const words = document.getElementById(button.getAttribute("aria-describedby") ?? "");
    return words?.textContent ?? null;
  };
  /** Returns the accessible labels of all rows in the search results list. */
  const listed = async () =>
    within(await found())
      .getAllByRole("option")
      .map((o) => o.getAttribute("aria-label") ?? o.textContent);
  const ids = (list: HTMLElement) =>
    within(list)
      .getAllByRole("option")
      .map((o) => Number(/#(\d+)/.exec(o.textContent ?? "")?.[1]));

  it("starts off, and opens a panel of the core's prototypes, each a tap, found by their names in sys", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const exit = server.exitPrototype();
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await openGallery();
    const button = toggle("Made from…");
    expect([button.getAttribute("aria-expanded"), madeFrom().hidden]).toEqual(["false", true]);
    expect(sent(server, "GET", "/api/objects/0")).toEqual([]); // deferred until opened

    await userEvent.click(button);
    expect([button.getAttribute("aria-expanded"), madeFrom().hidden]).toEqual(["true", false]);
    expect(screen.getByRole("group", { name: "Made from" })).toBe(madeFrom());
    const common = await within(madeFrom()).findByRole("group", { name: "The core's prototypes" });
    // Ordered as defined on #0 (room, exit, thing, player), labeled with the active radio mode.
    await waitFor(() =>
      expect(within(common).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
        "Made from Generic Room",
        "Made from Generic Exit",
        "Made from Generic Thing",
        "Made from Generic Player",
      ]),
    );
    expect(within(common).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Generic Room",
      "Generic Exit",
      "Generic Thing",
      "Generic Player",
    ]);
    expect(within(madeFrom()).getByRole("radio", { name: "made from" })).toHaveProperty("checked", true);
    expect(within(madeFrom()).getByRole("group", { name: "Show what is" })).toBeDefined();
    expect(exit).toBeGreaterThan(0);
  });

  it("keeps what is made from one with a tap, at any remove, then clears it with the cross", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    server.obj(lamp.id).fertile = true;
    const small = make(server, { parent: lamp.id, name: "a small lamp", where: "inventory" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await openGallery();
    await userEvent.click(toggle("Made from…"));
    await userEvent.click(await within(madeFrom()).findByRole("button", { name: "Made from Generic Thing" }));

    await waitFor(() => expect(sent(server, "GET", `/api/objects?q=&from=${THING}`)).toHaveLength(1));
    const list = await found();
    await waitFor(() => expect(ids(list)).toEqual(madeOf(server, THING)));
    expect(ids(list)).toEqual(expect.arrayContaining([THING, ROCK, CHATTERBOX, PET, lamp.id, small.id]));
    // Selecting a prototype closes the panel, returns focus to the toggle, and shows an active filter chip.
    expect([toggle("Made from…").getAttribute("aria-expanded"), madeFrom().hidden]).toEqual(["false", true]);
    expect(document.activeElement).toBe(toggle("Made from…"));
    expect(chip()).toBe("Made from Generic Thing");

    await userEvent.click(toggle("Clear made from Generic Thing"));
    expect(await prototypes()).toBeDefined(); // clearing the only filter returns to the gallery
    expect(chip()).toBeNull();
    expect(toggle("Made from…").hasAttribute("aria-describedby")).toBe(false);
    expect(document.activeElement).toBe(toggle("Made from…"));
  });

  it("keeps everything else with Not made from, so everything but exits is one choice", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const exit = server.exitPrototype();
    const north = make(server, { parent: exit, name: "north", where: "nowhere" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await openGallery();
    await userEvent.click(toggle("Made from…"));
    await userEvent.click(within(madeFrom()).getByRole("radio", { name: "not made from" }));
    await userEvent.click(await within(madeFrom()).findByRole("button", { name: "Not made from Generic Exit" }));

    await waitFor(() => expect(sent(server, "GET", `/api/objects?q=&not_from=${exit}`)).toHaveLength(1));
    const list = await found();
    await waitFor(() => expect(ids(list)).toContain(ROCK));
    expect(ids(list)).not.toContain(exit);
    expect(ids(list)).not.toContain(north.id);
    expect(chip()).toBe("Not made from Generic Exit");

    // Switching back to "made from" keeps the same object and flips the filter.
    await userEvent.click(toggle("Made from…"));
    expect(within(madeFrom()).getByRole("radio", { name: "not made from" })).toHaveProperty("checked", true);
    await userEvent.click(within(madeFrom()).getByRole("radio", { name: "made from" }));
    await waitFor(() => expect(sent(server, "GET", `/api/objects?q=&from=${exit}`)).toHaveLength(1));
    await waitFor(() => expect(ids(list)).toEqual([exit, north.id]));
    expect(chip()).toBe("Made from Generic Exit");
    expect(madeFrom().hidden).toBe(false);
    await userEvent.keyboard("{Escape}");
    expect(madeFrom().hidden).toBe(true);
    expect(document.activeElement).toBe(toggle("Made from…"));
  });

  it("picks any other object with the picker, by its number or its name", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ROCK).fertile = true;
    const pebble = make(server, { parent: ROCK, name: "a pebble", where: "inventory" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await openGallery();
    await userEvent.click(toggle("Made from…"));
    await userEvent.type(within(madeFrom()).getByRole("searchbox", { name: "Another object" }), `#${ROCK}{Enter}`);

    await waitFor(() => expect(sent(server, "GET", `/api/objects?q=&from=${ROCK}`)).toHaveLength(1));
    await waitFor(async () => expect(ids(await found())).toEqual([ROCK, pebble.id]));
    expect(chip()).toBe("Made from a grey rock");
    // Reopening the panel shows the selected chip and allows clearing it.
    await userEvent.click(toggle("Made from…"));
    expect(within(madeFrom()).getByRole("button", { name: `#${ROCK} a grey rock` })).toBeDefined();
    await userEvent.click(within(madeFrom()).getByRole("button", { name: "Clear what they are made from" }));
    expect(await prototypes()).toBeDefined();

    // Select by name search with "not made from" pre-selected.
    await userEvent.click(toggle("Made from…"));
    await userEvent.click(within(madeFrom()).getByRole("radio", { name: "not made from" }));
    await userEvent.type(within(madeFrom()).getByRole("searchbox", { name: "Another object" }), "pebb");
    await userEvent.click(
      await within(madeFrom()).findByRole("button", { name: new RegExp(`^a pebble #${pebble.id}`) }),
    );
    await waitFor(() => expect(sent(server, "GET", `/api/objects?q=&not_from=${pebble.id}`)).toHaveLength(1));
    expect(chip()).toBe("Not made from a pebble");
    expect(await listed()).not.toContain(`a pebble #${pebble.id}`);
  });

  it("narrows alike with Mine, Can make from and the text, all of which must hold", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    const lampRoom = make(server, { parent: ROOM, name: "the lamp room", where: "nowhere" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await openGallery();
    await userEvent.click(toggle("Mine"));
    await userEvent.click(toggle("Made from…"));
    await userEvent.click(await within(madeFrom()).findByRole("button", { name: "Made from Generic Thing" }));
    await waitFor(() => expect(sent(server, "GET", `/api/objects?q=&filter=mine&from=${THING}`)).toHaveLength(1));
    await userEvent.type(box(), "lamp");
    await waitFor(() => expect(sent(server, "GET", `/api/objects?q=lamp&filter=mine&from=${THING}`)).toHaveLength(1));
    await waitFor(async () => expect(ids(await found())).toEqual([lamp.id]));
    await userEvent.click(toggle("Can make from"));
    await waitFor(() =>
      expect(sent(server, "GET", `/api/objects?q=lamp&filter=creatable&filter=mine&from=${THING}`)).toHaveLength(1),
    );
    await userEvent.click(toggle("Made from…"));
    await userEvent.click(within(madeFrom()).getByRole("radio", { name: "not made from" }));
    await waitFor(() =>
      expect(sent(server, "GET", `/api/objects?q=lamp&filter=creatable&filter=mine&not_from=${THING}`)).toHaveLength(
        1,
      ),
    );
    await waitFor(async () => expect(ids(await found())).toEqual([lampRoom.id]));
    // Clearing the other filters and search text still keeps the filtered list while "Not made from" is active.
    await userEvent.click(toggle("Mine"));
    await userEvent.click(toggle("Can make from"));
    await userEvent.clear(box());
    await waitFor(() => expect(sent(server, "GET", `/api/objects?q=&not_from=${THING}`)).toHaveLength(1));
    expect(screen.queryByRole("region", { name: "Gallery" })).toBeNull();
    expect(chip()).toBe("Not made from Generic Thing");
  });

  it("asks the mock what the server answers: what is made from it, all else, and a 400 for no object", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const exit = server.exitPrototype();
    const north = make(server, { parent: exit, name: "north", where: "nowhere" });
    const all = [...server.objects.keys()].sort((a, b) => a - b);
    const search = async (query: string) => {
      const reply = await fetch(`/api/objects?${query}`);
      return [reply.status, await reply.json()] as const;
    };
    const idsOf = (found: { id: number }[]) => found.map((f) => f.id);
    const [, exits] = await search(`q=&from=${exit}`);
    expect(idsOf(exits)).toEqual([exit, north.id]);
    const [, rest] = await search(`q=&not_from=${exit}`);
    expect(idsOf(rest)).toEqual(all.filter((id) => id !== exit && id !== north.id));
    const [, both] = await search(`q=&from=${exit}&not_from=${north.id}`);
    expect(idsOf(both)).toEqual([exit]);
    expect(await search("q=&from=999")).toEqual([400, { error: "#999 is not a valid object" }]);
    expect(await search("q=&not_from=exit")).toEqual([
      400,
      { error: "Give 'not_from' as an object's number, such as not_from=12." },
    ]);
  });
});

describe("Create from this", () => {
  it("is there for what the player may make things from, and says why not of the rest", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    // Non-fertile object owned by another player.
    await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
    const rock = await view(`a grey rock (#${ROCK})`);
    expect(within(rock).queryByRole("button", { name: "Create from this" })).toBeNull();
    expect(within(rock).getByText("Not fertile. Only its owner can make things from it.")).toBeDefined();
    // Fertile prototype and an object owned by Alice.
    await userEvent.click(within(rock).getAllByRole("button", { name: `#${THING} Generic Thing` })[0]);
    expect(
      within(await view(`Generic Thing (#${THING})`)).getByRole("button", { name: "Create from this" }),
    ).toBeDefined();
    await searchAndChoose("lamp", `a lamp #${lamp.id}`);
    const mine = await view(`a lamp (#${lamp.id})`);
    expect(within(mine).getByRole("button", { name: "Create from this" })).toBeDefined();
    expect(within(mine).queryByText(/^Not fertile/)).toBeNull();
  });

  it("says in its form what of another player's prototype stays theirs on the copy", async () => {
    // Bob's fertile prototype defines `notes` without the `c` flag, so copies keep Bob as property owner.
    const server = mockServer({ loggedIn: "alice" });
    const bob = server.makePlayer("bob", "Bob", MOCK_PASSWORD).player;
    const id = make(server, { parent: THING, name: "a notice board", where: "inventory" }).id;
    const o = server.obj(id);
    Object.assign(o, { owner: bob, fertile: true });
    o.props.notes = { value: [], owner: bob, perms: "r", defines: true };
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await searchAndChoose("notice board", `a notice board #${id}`);
    await userEvent.click(within(await view(`a notice board (#${id})`)).getByRole("button", { name: "Create from this" }));
    const form = screen.getByRole("form", { name: "New a notice board" });
    expect((await within(form).findByRole("note")).textContent).toBe(
      "The value of notes stays Bob's on your copy. Only Bob and wizards can change it.",
    );
    // Alice's own prototype shows no ownership notice.
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" }).id;
    await userEvent.click(within(form).getByRole("button", { name: "Cancel" }));
    await searchAndChoose("lamp", `a lamp #${lamp}`);
    await userEvent.click(within(await view(`a lamp (#${lamp})`)).getByRole("button", { name: "Create from this" }));
    const mine = screen.getByRole("form", { name: "New a lamp" });
    await waitFor(() => expect(sent(server, "GET", `/api/objects/${MERLIN}`).length).toBeGreaterThan(0));
    await new Promise((done) => setTimeout(done, 20));
    expect(within(mine).queryByRole("note")).toBeNull();
  });

  it("is there for a wizard on anything", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
    expect(
      within(await view(`a grey rock (#${ROCK})`)).getByRole("button", { name: "Create from this" }),
    ).toBeDefined();
  });

  it("opens the form in the pane, shows what it makes, and Back shows what it was made from", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const onCreated = vi.fn();
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} onCreated={onCreated} />);
    const form = await createFrom("Generic Chatterbox", CHATTERBOX);
    expect(screen.queryByRole("article")).toBeNull();
    // Form fields are pre-populated from the prototype's declared defaults.
    expect(within(form).getByLabelText("greeting")).toHaveProperty("value", "Hello!");
    await userEvent.type(within(form).getByLabelText("Name"), "Polly");
    await userEvent.click(within(form).getByLabelText("Here, in this room"));
    await userEvent.type(within(form).getByLabelText("greeting"), " Welcome.");
    await userEvent.click(within(form).getByRole("button", { name: "Create" }));

    const polly = await view(/^Polly \(#\d+\)$/);
    expect(screen.queryByRole("form", { name: "New Generic Chatterbox" })).toBeNull();
    expect(sent(server, "POST", "/api/objects").map((r) => r.body)).toEqual([
      { parent: CHATTERBOX, name: "Polly", where: "here", props: { greeting: "Hello! Welcome." } },
    ]);
    expect(onCreated).toHaveBeenCalledOnce();
    const [info, where] = onCreated.mock.calls[0];
    expect(info).toMatchObject({ name: "Polly", parent: { id: CHATTERBOX }, location: { id: FIRST_ROOM } });
    expect(where).toBe("here");
    // Gallery creation count updates to include the new object.
    await userEvent.click(box());
    await waitFor(async () => expect(rows(await prototypes())[0]).toMatch(/^Generic Chatterbox #\d+fertile1 made/));
    await userEvent.click(within(polly).getByRole("button", { name: "Back" }));
    expect(await view(`Generic Chatterbox (#${CHATTERBOX})`)).toBeDefined();
  });

  it("returns to the form as it was, with Back, from an object shown from it; and Cancel to what it makes from", async () => {
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await room();
    const form = await createFrom("Generic Pet", PET);
    await userEvent.type(within(form).getByLabelText("Name"), "Tib");
    await userEvent.type(within(form).getByLabelText("home"), `${ROCK}{Enter}`);
    await userEvent.click(await within(form).findByRole("button", { name: `#${ROCK} a grey rock` }));
    const rock = await view(`a grey rock (#${ROCK})`);
    expect(screen.queryByRole("form", { name: "New Generic Pet" })).toBeNull();

    await userEvent.click(within(rock).getByRole("button", { name: "Back" }));
    const again = screen.getByRole("form", { name: "New Generic Pet" });
    expect(within(again).getByLabelText("Name")).toHaveProperty("value", "Tib");
    expect(within(again).getByRole("button", { name: `#${ROCK} a grey rock` })).toBeDefined();

    await userEvent.click(within(again).getByRole("button", { name: "Cancel" }));
    const pet = await view(`Generic Pet (#${PET})`);
    expect(screen.queryByRole("form", { name: "New Generic Pet" })).toBeNull();
    await userEvent.click(within(pet).getByRole("button", { name: "Back" }));
    expect(await room()).toBeDefined();
    expect(screen.getByRole("button", { name: "Back" })).toHaveProperty("disabled", true);
  });

  it("says when the player is over their quota, and makes nothing", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.objectLimit = 0;
    const onCreated = vi.fn();
    const onQuotaChanged = vi.fn();
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} onCreated={onCreated} onQuotaChanged={onQuotaChanged} />);
    const form = await createFrom("Generic Chatterbox", CHATTERBOX);
    await userEvent.type(within(form).getByLabelText("Name"), "Polly{Enter}");
    expect((await within(form).findByRole("alert")).textContent).toBe(
      "Over your quota: You own 0 objects, which is your quota.",
    );
    expect(onQuotaChanged).toHaveBeenCalledOnce();
    expect(onCreated).not.toHaveBeenCalled();
  });
});

describe("The objects pane, reacting to a changed event", () => {
  it("re-fetches the object shown when a changed event names it, and not when it names another", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const browser = (changed?: { id: number; seq: number }) => (
      <ObjectBrowser me={merlin} onOpenVerb={vi.fn()} changed={changed} />
    );
    const { rerender } = render(browser());
    await view(`The First Room (#${FIRST_ROOM})`);
    const fetches = () => sent(server, "GET", `/api/objects/${FIRST_ROOM}`).length;
    const before = fetches();

    // Ignore changed events for other objects; re-fetch once when the displayed object changes.
    rerender(browser({ id: ROCK, seq: 1 }));
    rerender(browser({ id: FIRST_ROOM, seq: 2 }));
    await waitFor(() => expect(fetches()).toBe(before + 1));
    expect(within(await view(`The First Room (#${FIRST_ROOM})`)).getByRole("button", { name: "Refresh The First Room" })).toBeDefined();
  });
});

describe("madeLabel and firstLine", () => {
  it("say how many were made, and the first line of a description", () => {
    expect([madeLabel(0), madeLabel(1), madeLabel(12)]).toEqual(["none made yet", "1 made", "12 made"]);
    expect(firstLine("  A lamp.\nIt glows.\n")).toBe("A lamp.");
    expect(firstLine("")).toBe("");
  });
});
