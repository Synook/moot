import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import {
  ALICE,
  CHATTERBOX,
  FIRST_ROOM,
  MERLIN,
  mockPassThrough,
  notProgrammer,
  PET,
  PLAYER,
  ROCK,
  ROOM,
  ROOT,
  THING,
  type MockServer,
} from "../../mock/server";
import { keywordVerbProblem } from "../../keywords";
import type { Me, ObjectInfo, Value } from "../../moot";
import {
  cssRule,
  cssRules,
  make,
  mockServer,
  recycleIn,
  rowAction,
  searchAndChoose,
  searchBox,
  sent,
  stylesheet,
  unfoldInherited,
  verbNamed,
  withoutRoutes,
} from "../../test/helpers";
import { CHIPS_SHOWN } from "../common/ChipRow";
import { NOT_FLOAT, NOT_JSON } from "./Fields";
import fieldStyles from "./Fields.module.css";
import chipStyles from "./ObjChip.module.css";
import styles from "./ObjectBrowser.module.css";
import {
  galleryNote,
  NEW_PROP_PERMS,
  NEW_VALUES,
  NO_NAME,
  ObjectBrowser,
  PERMS_C_HINT,
  SEARCH_DELAY,
  type TextRequest,
} from "./ObjectBrowser";
import { LONG_TEXT } from "./ValueEditor";
import { VerbEditor } from "../editor/VerbEditor";

const alice: Me = { login: "alice", player: ALICE, name: "Alice" };
const merlin: Me = { login: "merlin", player: 2, name: "Merlin" };

const view = (name: string) => screen.findByRole("article", { name });

describe("ObjectBrowser", () => {
  it("starts in the player's room, found from the player's location", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    const player = server.log.indexOf(`GET /api/objects/${ALICE}`);
    expect(player).toBeGreaterThanOrEqual(0);
    expect(server.log.indexOf(`GET /api/objects/${FIRST_ROOM}`)).toBeGreaterThan(player);
    const contents = within(room).getByText("Contents").nextElementSibling as HTMLElement;
    expect(
      within(contents)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["#2 Merlin", `#${ROCK} a grey rock`, `#${ALICE} Alice`]);
  });

  it("searches once the player stops typing, and shows what it finds", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    const box = await searchBox();
    await userEvent.click(box);
    const searches = () => server.log.filter((line) => line.startsWith("GET /api/objects?"));
    // Use fake timers so the debounce fires deterministically regardless of machine speed.
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      for (const typed of ["r", "ro", "roc", "rock"]) fireEvent.change(box, { target: { value: typed } });
      await act(() => vi.advanceTimersByTimeAsync(SEARCH_DELAY - 1));
      expect(searches()).toEqual([]);
      await act(() => vi.advanceTimersByTimeAsync(1));
      expect(searches()).toEqual(["GET /api/objects?q=rock"]);
    } finally {
      vi.useRealTimers();
    }
    const results = screen.getByRole("region", { name: "Search results" });
    // Option label includes name and ID; description includes location and owner.
    const option = await within(results).findByRole("option", { name: `a grey rock #${ROCK}` });
    expect(option.textContent).toBe(`a grey rock #${ROCK}in The First Room · owned by Merlin`);
    expect(document.getElementById(option.getAttribute("aria-describedby")!)?.textContent).toBe(
      "in The First Room · owned by Merlin",
    );

    await userEvent.click(option);
    const rock = await view(`a grey rock (#${ROCK})`);
    expect(screen.queryByRole("listbox")).toBeNull();
    const facts = (name: string) => (within(rock).getByText(name).nextElementSibling as HTMLElement).textContent;
    expect([facts("Parent"), facts("Owner"), facts("Location")]).toEqual([
      `#${THING} Generic Thing`,
      "#2 Merlin",
      `#${FIRST_ROOM} The First Room`,
    ]);
    // Own properties appear first; inherited properties start collapsed under a summary row.
    const rows = () =>
      within(within(rock).getByRole("table"))
        .getAllByRole("row")
        .slice(1)
        .map((r) => r.textContent);
    expect(rows()).toEqual(["noteSmooth.rw", "Inherited 3 properties"]);
    await unfoldInherited(rock);
    // Definer names are resolved: #1 (Root Class) is fetched because it isn't in the rock's response.
    await waitFor(() =>
      expect(rows()).toEqual([
        "noteSmooth.rw",
        "Inherited 3 properties",
        `weight from #${THING} Generic Thing3rc`,
        `description from #${ROOT} Root Classemptyr`,
        `aliases from #${ROOT} Root Class[]rc`,
      ]),
    );
    expect(searches()).toEqual(["GET /api/objects?q=rock"]);
    expect(sent(server, "GET", `/api/objects/${ROOT}`)).toHaveLength(1); // fetched once despite multiple chips
    expect(sent(server, "GET", `/api/objects/${THING}`)).toHaveLength(0); // already named as the rock's parent
    const verbs = within(rock).getByRole("region", { name: "Verbs" });
    expect(within(verbs).getByRole("button", { name: verbNamed("describe") })).toBeDefined();
    expect(within(verbs).getByRole("button", { name: `#${ROOT} Root Class` }).title).toBe(`Root Class (#${ROOT})`);
    expect(within(verbs).getByRole("button", { name: `#${ROOT} Root Class` }).parentElement?.textContent).toBe(
      `on #${ROOT} Root Class rx`,
    );
  });

  it("shows an object a property holds as a chip, by its name, which shows that object", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    const asked = sent(server, "GET", `/api/objects/${FIRST_ROOM}`).length;
    await userEvent.type(await searchBox(), "#0{Enter}");
    await userEvent.click(await screen.findByRole("option", { name: "System Object #0" }));
    const sys = await view("System Object (#0)");
    const row = within(within(sys).getByRole("table")).getByRole("row", { name: /start_room/ });
    const chip = within(row).getByRole("button", { name: `#${FIRST_ROOM} The First Room` }); // already cached from initial view
    expect(chip.title).toBe(`The First Room (#${FIRST_ROOM})`);
    expect(sent(server, "GET", `/api/objects/${FIRST_ROOM}`)).toHaveLength(asked);
    await userEvent.click(chip);
    await view(`The First Room (#${FIRST_ROOM})`);
    expect(sent(server, "GET", `/api/objects/${FIRST_ROOM}`)).toHaveLength(asked + 1);
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    await view("System Object (#0)");
  });

  it("shows an object that is not there by its number", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    server.obj(ROCK).props.note.value = { __obj__: 404 };
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
    const rock = await view(`a grey rock (#${ROCK})`);
    const row = within(within(rock).getByRole("table")).getByRole("row", { name: /note/ });
    await waitFor(() => expect(sent(server, "GET", "/api/objects/404")).toHaveLength(1));
    await waitFor(() => expect(within(row).getByTitle("There is no #404").textContent).toBe("#404"));
    expect(within(row).queryByRole("button", { name: /^#404/ })).toBeNull();
  });

  it("says it is searching once while a search waits, and not when the search fails", async () => {
    const server = mockServer({ loggedIn: "alice" });
    // Hold search requests so the test can inspect loading state before rejecting.
    const held: ((answer: Promise<Response>) => void)[] = [];
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).includes("/api/objects?")
        ? new Promise<Response>((resolve) => held.push((answer) => resolve(answer)))
        : server.fetch(input, init),
    );
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.type(await searchBox(), "rock{Enter}");
    await waitFor(() => expect(held).toHaveLength(1));
    const results = screen.getByRole("region", { name: "Search results" });
    expect(within(results).getAllByText("Searching…")).toHaveLength(1);

    await act(async () => held[0](Promise.reject(new TypeError("Failed to fetch"))));
    expect(await within(results).findByRole("alert")).toBeDefined();
    expect(within(results).queryByText("Searching…")).toBeNull();
  });

  it("finds nothing for a search with no match", async () => {
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.type(await searchBox(), "zebra{Enter}");
    expect(await screen.findByText("Nothing is called that.")).toBeDefined();
  });

  it("edits a writable string as text, with no quotes, with PUT", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
    await view(`a grey rock (#${ROCK})`);
    expect(screen.queryByRole("button", { name: "Edit weight" })).toBeNull(); // not writable
    await userEvent.click(screen.getByRole("button", { name: "Edit note" }));
    const field = screen.getByRole("textbox", { name: "Value of note" });
    expect(field.tagName).toBe("TEXTAREA");
    expect(field).toHaveProperty("value", "Smooth.");
    expect(document.activeElement).toBe(field);

    // Shift+Enter inserts a newline; Enter submits.
    await userEvent.clear(field);
    await userEvent.type(field, 'Rough, and "cold".{Shift>}{Enter}{/Shift}Very.{Enter}');
    await screen.findByText('Rough, and "cold".');
    expect(sent(server, "PUT", `/api/objects/${ROCK}/props/note`).map((r) => r.body)).toEqual([
      { value: 'Rough, and "cold".\nVery.' },
    ]);
    expect(screen.queryByRole("textbox", { name: "Value of note" })).toBeNull();
  });

  it("opens a verb where it is defined", async () => {
    mockServer({ loggedIn: "alice" });
    const onOpenVerb = vi.fn();
    render(<ObjectBrowser me={alice} onOpenVerb={onOpenVerb} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    const verbs = within(room).getByRole("region", { name: "Verbs" });
    expect(within(verbs).getByRole("list", { name: `Commands of #${ROOM}.look` }).textContent).toBe(
      "l*ookl*ook [at|in|on] <thing>",
    );
    await userEvent.click(within(verbs).getByRole("button", { name: verbNamed("look") }));
    expect(onOpenVerb).toHaveBeenCalledWith({ object: ROOM, verb: "look" });
  });

  it("opens a verb a thing of the player's inherits with that thing's schedule, where they may set it", async () => {
    // Alice owns the parrot (parent: Merlin's chatterbox). She can schedule `hear` (executable) on it, but not `mutter` (non-executable).
    const server = mockServer({ loggedIn: "alice" });
    const parrot = make(server, { parent: CHATTERBOX, name: "a parrot", where: "inventory" });
    server.obj(CHATTERBOX).verbs.mutter = { ...server.obj(CHATTERBOX).verbs.hear, perms: "r" };
    const onOpenVerb = vi.fn();
    render(<ObjectBrowser me={alice} onOpenVerb={onOpenVerb} start={parrot.id} />);
    const verbs = within(await view(`a parrot (#${parrot.id})`)).getByRole("region", { name: "Verbs" });
    await userEvent.click(within(verbs).getByRole("button", { name: verbNamed("hear") }));
    expect(onOpenVerb).toHaveBeenLastCalledWith({ object: CHATTERBOX, verb: "hear", on: parrot.id });
    await userEvent.click(within(verbs).getByRole("button", { name: verbNamed("mutter") }));
    expect(onOpenVerb).toHaveBeenLastCalledWith({ object: CHATTERBOX, verb: "mutter" });
  });

  it("lists the verbs by name, case aside, each where it is defined, in whatever order they come", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const room = server.obj(FIRST_ROOM);
    const fumble = room.verbs.fumble;
    room.verbs = { zap: { ...fumble }, fumble, Bark: { ...fumble }, apple: { ...fumble } };
    // Simulate an older server returning verbs unsorted (reversed here).
    let older = false;
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
      const [status, reply] = handle(method, url, body);
      if (!older || url.pathname !== `/api/objects/${FIRST_ROOM}`) return [status, reply];
      const info = reply as ObjectInfo;
      return [status, { ...info, verbs: [...info.verbs].reverse() }];
    });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const listed = async () => {
      const verbs = within(await view(`The First Room (#${FIRST_ROOM})`)).getByRole("region", { name: "Verbs" });
      return [...verbs.querySelectorAll(":scope > ul > li > div > button:first-child")].map((b) =>
        b.getAttribute("title"),
      );
    };
    const inOrder = [
      `Open #${FIRST_ROOM}.apple`,
      `Open #${FIRST_ROOM}.Bark`,
      `Open #${ROOT}.describe`,
      `Open #${FIRST_ROOM}.fumble`,
      `Open #${ROOM}.look`,
      `Open #${FIRST_ROOM}.zap`,
    ];
    expect(await listed()).toEqual(inOrder);
    const [, reply] = server.handle("GET", new URL(`http://mock/api/objects/${FIRST_ROOM}`), undefined);
    const names = (reply as ObjectInfo).verbs.map((v) => v.name);
    expect(names).toEqual(["apple", "Bark", "describe", "fumble", "look", "zap"]);
    older = true;
    await userEvent.click(screen.getByRole("button", { name: "Refresh The First Room" }));
    await waitFor(() => expect(sent(server, "GET", `/api/objects/${FIRST_ROOM}`).length).toBeGreaterThan(1));
    expect(await listed()).toEqual(inOrder); // still sorted with reversed server response
  });

  it("offers to add verbs and properties only to what the player may change", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const onOpenVerb = vi.fn();
    render(<ObjectBrowser me={alice} onOpenVerb={onOpenVerb} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    expect(screen.queryByRole("button", { name: "Add verb" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add property" })).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: `#${ALICE} Alice` }));
    await view(`Alice (#${ALICE})`);
    await userEvent.click(screen.getByRole("button", { name: "Add property" }));
    const form = screen.getByRole("form", { name: "Add a property" });
    await userEvent.type(within(form).getByLabelText("Property name"), "mood");
    await userEvent.type(within(form).getByLabelText("Value"), "cheerful");
    await userEvent.clear(within(form).getByLabelText("Perms"));
    await userEvent.type(within(form).getByLabelText("Perms"), "rw");
    await userEvent.click(within(form).getByRole("button", { name: "Add" }));
    await screen.findByText("cheerful");
    expect(sent(server, "POST", `/api/objects/${ALICE}/props`).map((r) => r.body)).toEqual([
      { name: "mood", value: "cheerful", perms: "rw" },
    ]);

    await userEvent.click(screen.getByRole("button", { name: "Add verb" }));
    await userEvent.type(screen.getByLabelText("Verb name"), "wave{Enter}");
    expect(onOpenVerb).toHaveBeenCalledWith({ object: ALICE, verb: "wave", isNew: true });
    expect(sent(server, "POST", `/api/objects/${ALICE}/verbs/wave/override`)).toEqual([]);

    // Adding a verb with an inherited name creates a pass-through override on the server and opens it.
    await userEvent.click(screen.getByRole("button", { name: "Add verb" }));
    await userEvent.type(screen.getByLabelText("Verb name"), "inventory{Enter}");
    await waitFor(() => expect(onOpenVerb).toHaveBeenCalledWith({ object: ALICE, verb: "inventory", isNew: false }));
    expect(sent(server, "POST", `/api/objects/${ALICE}/verbs/inventory/override`)).toHaveLength(1);
    expect(server.obj(ALICE).verbs.inventory.source).toMatch(/return inherited\(\)\n$/);
  });

  it("says a property with no name has none, with the focus kept in its field, and sends nothing", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    await view(`Alice (#${ALICE})`);
    await userEvent.click(screen.getByRole("button", { name: "Add property" }));
    const form = screen.getByRole("form", { name: "Add a property" });
    const name = within(form).getByRole("textbox", { name: "Property name" });
    expect(name.getAttribute("aria-invalid")).toBeNull();
    await userEvent.click(within(form).getByRole("button", { name: "Add" }));
    const alert = within(form).getByRole("alert");
    expect(alert.textContent).toBe(NO_NAME);
    expect(NO_NAME).toBe("It has no name."); // matches declarations editor copy
    expect(document.activeElement).toBe(name);
    expect(name.getAttribute("aria-invalid")).toBe("true");
    expect(name.getAttribute("aria-describedby")).toBe(alert.id);
    // Whitespace-only input is also rejected on Enter.
    await userEvent.type(name, "   {Enter}");
    expect(within(form).getByRole("alert").textContent).toBe(NO_NAME);
    expect(document.activeElement).toBe(name);
    expect(sent(server, "POST", `/api/objects/${ALICE}/props`)).toEqual([]);
    // Typing a valid name clears the error; submitting closes the form.
    await userEvent.clear(name);
    await userEvent.type(name, "mood");
    expect(within(form).queryByRole("alert")).toBeNull();
    expect(name.getAttribute("aria-invalid")).toBeNull();
    await userEvent.click(within(form).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(screen.queryByRole("form", { name: "Add a property" })).toBeNull());
    expect(sent(server, "POST", `/api/objects/${ALICE}/props`).map((r) => r.body)).toEqual([
      { name: "mood", value: "", perms: "rc" },
    ]);
  });

  // Without the `c` flag, child objects keep the prototype owner as property owner, preventing child owners from editing it.
  it("starts a new property's perms at rc, as the core's own, and says under them what c does", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    await view(`Alice (#${ALICE})`);
    await userEvent.click(screen.getByRole("button", { name: "Add property" }));
    const form = screen.getByRole("form", { name: "Add a property" });
    const perms = within(form).getByRole("textbox", { name: "Perms" });
    expect(perms).toHaveProperty("value", "rc");
    expect(NEW_PROP_PERMS).toBe("rc");
    expect(within(form).getByRole("textbox", { description: PERMS_C_HINT })).toBe(perms);
    expect(within(form).getByText(PERMS_C_HINT).tagName).toBe("P"); // rendered as visible text, not just a tooltip
    await userEvent.type(within(form).getByRole("textbox", { name: "Property name" }), "motto");
    await userEvent.click(within(form).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(screen.queryByRole("form", { name: "Add a property" })).toBeNull());
    expect(sent(server, "POST", `/api/objects/${ALICE}/props`).map((r) => r.body)).toEqual([
      { name: "motto", value: "", perms: "rc" },
    ]);
  });

  describe("Add property's Type", () => {
    /** Opens the "Add a property" form on Alice, enters `name`, and optionally selects `type`. */
    async function adding(name: string, type?: string) {
      const article = screen.getByRole("article", { name: `Alice (#${ALICE})` });
      await userEvent.click(within(article).getByRole("button", { name: "Add property" }));
      const form = within(article).getByRole("form", { name: "Add a property" });
      await userEvent.type(within(form).getByRole("textbox", { name: "Property name" }), name);
      if (type) await userEvent.selectOptions(within(form).getByRole("combobox", { name: "Type" }), type);
      return form;
    }
    async function add(form: HTMLElement) {
      await userEvent.click(within(form).getByRole("button", { name: "Add" }));
      await waitFor(() => expect(form.isConnected).toBe(false));
    }
    async function aliceShown() {
      const server = mockServer({ loggedIn: "alice" });
      render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
      await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
      await view(`Alice (#${ALICE})`);
      return server;
    }
    const added = (server: MockServer) => sent(server, "POST", `/api/objects/${ALICE}/props`).map((r) => r.body);

    it("starts at Text, and gives each type the control it takes, starting as its value does", async () => {
      const server = await aliceShown();
      let form = await adding("motto");
      const type = within(form).getByRole("combobox", { name: "Type" }) as HTMLSelectElement;
      expect([...type.options].map((o) => o.textContent)).toEqual([
        "Text",
        "Number",
        "True or false",
        "List",
        "Dict",
        "Object",
        "JSON",
      ]);
      expect(type.selectedOptions[0].textContent).toBe("Text");
      expect(NEW_VALUES.map((v) => v.label)).toEqual([...type.options].map((o) => o.textContent));
      const text = within(form).getByRole("textbox", { name: "Value" });
      expect(text).toHaveProperty("value", "");
      await userEvent.type(text, "Onward, and up");
      await add(form);

      form = await adding("uses", "Number");
      const number = within(form).getByRole("spinbutton", { name: "Value" });
      expect(number).toHaveProperty("value", "0");
      await userEvent.clear(number);
      await userEvent.type(number, "2.5");
      await add(form);

      form = await adding("lit", "True or false");
      const flag = within(form).getByRole("checkbox", { name: "Value" });
      expect(flag).toHaveProperty("checked", false);
      await userEvent.click(flag);
      await add(form);

      form = await adding("scores", "List");
      expect(within(form).getByRole("button", { name: "Add item" })).toBeDefined();
      await add(form);
      form = await adding("notes", "Dict");
      expect(within(form).getByRole("button", { name: "Add entry" })).toBeDefined();
      await add(form);

      form = await adding("favourite", "Object");
      await userEvent.type(within(form).getByRole("searchbox", { name: "Value" }), `#${ROCK}{Enter}`);
      expect(await within(form).findByRole("button", { name: `#${ROCK} a grey rock` })).toBeDefined();
      await add(form);

      form = await adding("extra", "JSON");
      const json = within(form).getByRole("textbox", { name: "Value (JSON)" });
      expect(json).toHaveProperty("value", '""');
      await userEvent.clear(json);
      await userEvent.type(json, '{{"a": [[1, true, null]}');
      await add(form);

      // All types serialize to standard JSON payloads.
      expect(added(server)).toEqual([
        { name: "motto", value: "Onward, and up", perms: "rc" },
        { name: "uses", value: 2.5, perms: "rc" },
        { name: "lit", value: true, perms: "rc" },
        { name: "scores", value: [], perms: "rc" },
        { name: "notes", value: {}, perms: "rc" },
        { name: "favourite", value: { __obj__: ROCK }, perms: "rc" },
        { name: "extra", value: { a: [1, true, null] }, perms: "rc" },
      ]);
    });

    it("says to write true, false or null in JSON for Python's True, False or None, and sends nothing", async () => {
      const server = await aliceShown();
      const form = await adding("lit", "JSON");
      const json = within(form).getByRole("textbox", { name: "Value (JSON)" });
      for (const [typed, said] of [
        ["True", "That is not JSON. Write true for True."],
        ["[[False, 1]", "That is not JSON. Write false for False."],
        ['{{"x": None}', "That is not JSON. Write null for None."],
        ["{{x", NOT_JSON],
      ]) {
        await userEvent.clear(json);
        await userEvent.type(json, typed);
        await userEvent.click(within(form).getByRole("button", { name: "Add" }));
        expect(within(form).getByRole("alert").textContent).toBe(said);
      }
      expect(added(server)).toEqual([]);
      await userEvent.clear(json);
      await userEvent.type(json, '"True"'); // quoted string is valid JSON
      await add(form);
      expect(added(server)).toEqual([{ name: "lit", value: "True", perms: "rc" }]);
    });

    it("says what is wrong with a number, and starts another type afresh, as it starts", async () => {
      const server = await aliceShown();
      const form = await adding("uses", "Number");
      const number = within(form).getByRole("spinbutton", { name: "Value" });
      await userEvent.clear(number);
      await userEvent.click(within(form).getByRole("button", { name: "Add" }));
      expect(within(form).getByRole("alert").textContent).toBe(NOT_FLOAT);
      expect(added(server)).toEqual([]);
      // Switching types resets the value to that type's default and clears the error.
      await userEvent.selectOptions(within(form).getByRole("combobox", { name: "Type" }), "Text");
      expect(within(form).queryByRole("alert")).toBeNull();
      expect(within(form).getByRole("textbox", { name: "Value" })).toHaveProperty("value", "");
    });
  });

  it("says a verb with no name has none, with the focus kept in its field, and opens nothing", async () => {
    mockServer({ loggedIn: "alice" });
    const onOpenVerb = vi.fn();
    render(<ObjectBrowser me={alice} onOpenVerb={onOpenVerb} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    await view(`Alice (#${ALICE})`);
    await userEvent.click(screen.getByRole("button", { name: "Add verb" }));
    const form = screen.getByRole("form", { name: "Add a verb" });
    const name = within(form).getByRole("textbox", { name: "Verb name" });
    await userEvent.click(within(form).getByRole("button", { name: "Open in the editor" }));
    const alert = within(form).getByRole("alert");
    expect(alert.textContent).toBe(NO_NAME);
    expect(document.activeElement).toBe(name);
    expect(name.getAttribute("aria-describedby")).toBe(alert.id);
    expect(onOpenVerb).not.toHaveBeenCalled();
    // Canceling and reopening resets the form and clears prior errors.
    await userEvent.click(within(form).getByRole("button", { name: "Cancel" }));
    await userEvent.click(screen.getByRole("button", { name: "Add verb" }));
    expect(within(screen.getByRole("form", { name: "Add a verb" })).queryByRole("alert")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Open in the editor" }));
    expect(screen.getByRole("alert").textContent).toBe(NO_NAME);
    await userEvent.type(screen.getByRole("textbox", { name: "Verb name" }), "wave");
    expect(screen.queryByRole("alert")).toBeNull();
    await userEvent.keyboard("{Enter}");
    expect(onOpenVerb).toHaveBeenCalledWith({ object: ALICE, verb: "wave", isNew: true });
  });

  it("says as it is typed that a keyword can't name a verb, opens nothing, and offers the name to use", async () => {
    mockServer({ loggedIn: "alice" });
    const onOpenVerb = vi.fn();
    render(<ObjectBrowser me={alice} onOpenVerb={onOpenVerb} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    await view(`Alice (#${ALICE})`);
    for (const [keyword, instead] of [
      ["break", "break_it"],
      ["None", "None_it"],
      ["class", "class_it"],
    ]) {
      await userEvent.click(screen.getByRole("button", { name: "Add verb" }));
      const form = screen.getByRole("form", { name: "Add a verb" });
      const name = within(form).getByRole("textbox", { name: "Verb name" });
      await userEvent.type(name, keyword.slice(0, -1));
      expect(within(form).queryByRole("alert")).toBeNull();
      await userEvent.type(name, keyword.slice(-1));
      const said = within(form).getByRole("alert");
      expect(said.textContent).toBe(
        `Python keeps ${keyword} for itself, so a verb can't be named ${keyword}. ` +
          `Name it ${instead}, and give it the command ${keyword} <this>.`,
      );
      expect([name.getAttribute("aria-invalid"), name.getAttribute("aria-describedby")]).toEqual(["true", said.id]);
      await userEvent.keyboard("{Enter}");
      expect(onOpenVerb).not.toHaveBeenCalled();
      expect(document.activeElement).toBe(name);
      // Clicking the suggestion opens the new verb with the keyword preserved as a command.
      await userEvent.click(within(form).getByRole("button", { name: `Use ${instead}` }));
      expect(onOpenVerb).toHaveBeenCalledWith({
        object: ALICE,
        verb: instead,
        isNew: true,
        commands: [`${keyword} <this>`],
      });
      onOpenVerb.mockClear();
      expect(screen.queryByRole("form", { name: "Add a verb" })).toBeNull();
    }
    // Soft keywords like `match` are valid verb names.
    await userEvent.click(screen.getByRole("button", { name: "Add verb" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Verb name" }), "match{Enter}");
    expect(onOpenVerb).toHaveBeenCalledWith({ object: ALICE, verb: "match", isNew: true });
  });

  it("starts a new verb with the commands asked for, and the mock refuses a keyword as the server does", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    for (const keyword of ["break", "None", "class"]) {
      const [status, body] = server.handle(
        "PUT",
        new URL(`http://mock/api/objects/${FIRST_ROOM}/verbs/${keyword}`),
        { source: `def ${keyword}_it():\n    pass\n` },
      );
      expect([status, body]).toEqual([400, { error: keywordVerbProblem(keyword) }]);
    }
    render(<VerbEditor target={{ object: FIRST_ROOM, verb: "break_it", isNew: true, commands: ["break <this>"], seq: 1 }} />);
    expect(await screen.findByDisplayValue("break <this>")).toBeDefined();
    expect(server.obj(FIRST_ROOM).verbs.break).toBeUndefined();
  });

  it("names the field of a new property apart from the object's name, and each form in the view", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const polly = make(server, { parent: CHATTERBOX, name: "Polly", where: "here" });
    // Chatterbox declares `name` as a property.
    server.obj(polly.id).props.name = { value: "Polly", owner: ALICE, perms: "rc", defines: true };
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${polly.id} Polly` }));
    const article = await view(`Polly (#${polly.id})`);
    await userEvent.click(within(article).getByRole("button", { name: "Add property" }));
    await userEvent.click(within(article).getByRole("button", { name: "Add verb" }));
    const settings = within(article).getByRole("form", { name: "Settings of Polly" });
    const adding = within(article).getByRole("form", { name: "Add a property" });
    // Disambiguate input labels: object's `name` vs. "Property name" vs. "Verb name".
    expect(within(article).getAllByRole("textbox", { name: /^name$/i })).toEqual([
      within(settings).getByRole("textbox", { name: "name" }),
    ]);
    expect(within(adding).getByRole("textbox", { name: "Property name" })).toBeDefined();
    expect(within(article).getByRole("form", { name: "Add a verb" })).toBeDefined();
    expect(within(article).getByRole("textbox", { name: "Verb name" })).toBeDefined();
    // Each form has an accessible label, and Settings uses an explicit "Save settings" button.
    expect([...article.querySelectorAll("form")].map((f) => f.getAttribute("aria-label"))).toEqual([
      "Settings of Polly",
      "Add a property",
      "Add a verb",
    ]);
    expect(within(settings).getByRole("button", { name: "Save settings" })).toBeDefined();
  });

  it("lets a wizard add to anything", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    expect(screen.getByRole("button", { name: "Add verb" })).toBeDefined();
  });

  it("goes back, and to the room again", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    await userEvent.click(screen.getByRole("button", { name: `#${ROCK} a grey rock` }));
    await view(`a grey rock (#${ROCK})`);
    await userEvent.click(screen.getAllByRole("button", { name: `#${THING} Generic Thing` })[0]);
    await view(`Generic Thing (#${THING})`);
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    await view(`a grey rock (#${ROCK})`);
    server.obj(ALICE).location = THING; // simulate moving to another location
    await userEvent.click(screen.getByRole("button", { name: "Here" }));
    await view(`Generic Thing (#${THING})`);
  });
});

describe("ObjectBrowser, for what is built by form", () => {
  /** Creates Alice's pet in the first room and renders its object view. */
  async function showPet(server: MockServer, onRecycled = vi.fn(), onOpenText?: (request: TextRequest) => void) {
    const pet = make(server, { parent: PET, name: "Tibbles", where: "here", props: { lives: 8 } });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} onRecycled={onRecycled} onOpenText={onOpenText} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${pet.id} Tibbles` }));
    const article = await view(`Tibbles (#${pet.id})`);
    return { pet, article, form: within(article).getByRole("form", { name: "Settings of Tibbles" }) };
  }

  const control = (form: HTMLElement, name: string) => within(form).getByLabelText(name) as HTMLInputElement;
  const puts = (server: MockServer) => server.requests.filter((r) => r.method === "PUT");

  it("shows the declared properties first, as a form with a control for each type", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { article, form } = await showPet(server);
    const controls = ["sound", "story", "lives", "speed", "friendly", "tricks", "treats", "home"].map((name) => {
      const el = control(form, name);
      return [name, el.tagName, el.type, el.type === "checkbox" ? el.checked : el.value];
    });
    expect(controls).toEqual([
      ["sound", "INPUT", "text", "purrs"],
      ["story", "TEXTAREA", "textarea", ""],
      ["lives", "INPUT", "number", "8"],
      ["speed", "INPUT", "number", "1.5"],
      ["friendly", "INPUT", "checkbox", true],
      ["tricks", "TEXTAREA", "textarea", '["sit"]'],
      ["treats", "TEXTAREA", "textarea", '{"fish":5}'],
      ["home", "INPUT", "search", ""],
    ]);
    expect(within(form).getByText("How many lives it has left.")).toBeDefined();
    expect(within(form).queryAllByRole("button", { name: /in the editor$/ })).toEqual([]); // hidden when onOpenText is omitted
    // Each declared property cites Generic Pet as its defining prototype.
    const definers = within(form).getAllByRole("button", { name: `#${PET} Generic Pet` });
    expect(definers.map((chip) => chip.parentElement?.textContent)).toEqual(Array(8).fill(`from #${PET} Generic Pet`));
    expect(definers[0].title).toBe(`Generic Pet (#${PET})`);
    expect(
      within(article)
        .getAllByRole("heading", { level: 3 })
        .map((h) => h.textContent),
    ).toEqual(["Settings", "Other properties", "Verbs"]);
    // Undeclared properties remain in the table below; inherited rows start collapsed under the table header.
    const table = within(article).getByRole("table");
    expect(within(table).getAllByRole("row").map((r) => r.textContent)).toEqual([
      "NameValuePerms",
      "Inherited 4 properties",
    ]);
    await unfoldInherited(article);
    const rows = within(table)
      .getAllByRole("row")
      .filter((r) => r.querySelector("th[scope='row']"));
    await waitFor(() =>
      expect(rows.map((r) => r.querySelector("th")?.textContent)).toEqual([
        `description from #${ROOT} Root Class`,
        `key from #${PET} Generic Pet`,
        `weight from #${THING} Generic Thing`,
        `aliases from #${ROOT} Root Class`,
      ]),
    );
  });

  it("opens a declared text, list or dict in the editor pane, from the right of its perms", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const onOpenText = vi.fn();
    const { pet, form } = await showPet(server, vi.fn(), onOpenText);
    const links = () => within(form).queryAllByRole("button", { name: /^Open \w+ in the editor$/ });
    // Editor buttons appear for text, list, and dict fields—not numbers, booleans, or objects.
    expect(links().map((b) => b.getAttribute("aria-label"))).toEqual([
      "Open sound in the editor",
      "Open story in the editor",
      "Open tricks in the editor",
      "Open treats in the editor",
    ]);
    // Each button renders the "open" icon with a descriptive tooltip.
    expect(links().map((b) => [b.querySelector("svg")?.dataset.icon, b.textContent, b.title])).toEqual([
      ["open", "", "Open it in the editor"],
      ["open", "", "Open it in the editor"],
      ["open", "", "Open it in the editor, as JSON"],
      ["open", "", "Open it in the editor, as JSON"],
    ]);
    for (const link of links()) {
      const line = link.parentElement!; // perms line, with the open button trailing
      expect(line.className).toBe(fieldStyles.permsLine);
      expect(line.lastElementChild).toBe(link);
      expect(link.previousElementSibling?.textContent).toMatch(/^perms \w+/);
      expect(line.querySelector("label")).toBeNull();
    }
    const story = within(form).getByText("text, several lines").parentElement!;
    expect(within(story).queryByRole("button", { name: /in the editor$/ })).toBeNull();
    const css = await stylesheet("Fields.module.css");
    expect(cssRule(css, ".permsLine")).toMatchObject({ display: "flex", "flex-wrap": "wrap" });
    for (const link of links()) await userEvent.click(link);
    expect(onOpenText.mock.calls).toEqual([
      [{ object: pet.id, prop: "sound" }],
      [{ object: pet.id, prop: "story" }],
      [{ object: pet.id, prop: "tricks", json: true }],
      [{ object: pet.id, prop: "treats", json: true }],
    ]);
    expect(puts(server)).toEqual([]);
  });

  it("opens declared text that holds something else for now as JSON, which the text editor would not open", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const onOpenText = vi.fn();
    server.obj(PET).props.sound.value = null;
    const { pet, form } = await showPet(server, vi.fn(), onOpenText);
    await userEvent.click(within(form).getByRole("button", { name: "Open sound in the editor" }));
    expect(onOpenText).toHaveBeenCalledWith({ object: pet.id, prop: "sound", json: true });
  });

  it("chooses an object by its number, typed as #12 or 12", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { pet, form } = await showPet(server);
    const home = control(form, "home");
    expect(await within(form).findByRole("button", { name: `#${FIRST_ROOM} The First Room` })).toBeDefined();
    await userEvent.type(home, `#${ROCK}{Enter}`);
    expect(await within(form).findByRole("button", { name: `#${ROCK} a grey rock` })).toBeDefined();
    expect(home.value).toBe("");
    await userEvent.type(home, `${ROOM}{Enter}`);
    expect(await within(form).findByRole("button", { name: `#${ROOM} Generic Room` })).toBeDefined();
    await userEvent.type(home, "999{Enter}");
    expect((await within(form).findByRole("alert")).textContent).toBe("There is no #999.");
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    await within(form).findByText("Saved.");
    expect(sent(server, "PUT", `/api/objects/${pet.id}/props/home`).map((r) => r.body)).toEqual([
      { value: { __obj__: ROOM } },
    ]);
  });

  it("saves the declared properties changed, each with PUT, as values of their types", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { pet, form } = await showPet(server);
    const save = within(form).getByRole("button", { name: "Save settings" });
    expect(save).toHaveProperty("disabled", true);
    await userEvent.clear(control(form, "lives"));
    await userEvent.type(control(form, "lives"), "7");
    await userEvent.click(control(form, "friendly"));
    await userEvent.click(save);
    expect(await within(form).findByText("Saved.")).toBeDefined();
    expect(puts(server).map((r) => [r.path, r.body])).toEqual([
      [`/api/objects/${pet.id}/props/lives`, { value: 7 }],
      [`/api/objects/${pet.id}/props/friendly`, { value: false }],
    ]);
    // Re-fetches and displays the updated values.
    await waitFor(() => expect(sent(server, "GET", `/api/objects/${pet.id}`)).toHaveLength(2));
    expect(control(form, "lives").value).toBe("7");
    expect(control(form, "friendly").checked).toBe(false);
    expect(save).toHaveProperty("disabled", true);
  });

  it("checks a JSON value as it is typed, and sends nothing while it will not do", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { form } = await showPet(server);
    await userEvent.clear(control(form, "treats"));
    await userEvent.paste('{"fish": ');
    expect(within(form).getByRole("alert").textContent).toBe(
      'That is not JSON. A string needs quotes, such as "like this". An object is {"__obj__": 12}.',
    );
    expect(control(form, "treats").getAttribute("aria-invalid")).toBe("true");
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    expect(within(form).getByRole("status").textContent).toBe("Not saved. Fix what is marked.");
    expect(puts(server)).toHaveLength(0);

    await userEvent.click(within(form).getByRole("button", { name: "Undo changes" }));
    expect(control(form, "treats").value).toBe('{"fish":5}');
    expect(within(form).queryByRole("alert")).toBeNull();
  });

  it("shows the server's refusal at the field it was for", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) =>
      method === "PUT" && url.pathname.endsWith("/props/sound")
        ? [400, { error: "sound is declared str, and that is too long." }]
        : handle(method, url, body),
    );
    const { form } = await showPet(server);
    await userEvent.clear(control(form, "sound"));
    await userEvent.type(control(form, "sound"), "mews");
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    expect((await within(form).findByRole("alert")).textContent).toBe("sound is declared str, and that is too long.");
    expect(within(form).getByRole("status").textContent).toBe("Not saved: sound.");
    expect(control(form, "sound").value).toBe("mews");
  });

  it("changes the perms of a property with PUT, sending its value as it is", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
    const rock = await view(`a grey rock (#${ROCK})`);
    // Perms can only be edited where the property is defined (weight is inherited).
    expect(within(rock).queryByRole("button", { name: "Change perms of weight" })).toBeNull();
    await userEvent.click(within(rock).getByRole("button", { name: "Change perms of note" }));
    const editor = within(rock).getByRole("group", { name: "Perms of note" });
    expect(within(editor).getByRole("checkbox", { name: /^r / })).toHaveProperty("checked", true);
    expect(within(editor).getByRole("checkbox", { name: /^w / })).toHaveProperty("checked", true);
    await userEvent.click(within(editor).getByRole("checkbox", { name: /^w / }));
    await userEvent.click(within(editor).getByRole("checkbox", { name: /^c / }));
    await userEvent.click(within(editor).getByRole("button", { name: "Save perms" }));
    await waitFor(() => expect(within(rock).queryByRole("group", { name: "Perms of note" })).toBeNull());
    expect(sent(server, "PUT", `/api/objects/${ROCK}/props/note`).map((r) => r.body)).toEqual([
      { value: "Smooth.", perms: "rc" },
    ]);
    await waitFor(() =>
      expect(within(rock).getByRole("button", { name: "Change perms of note" }).textContent).toBe("rc"),
    );
  });

  it("changes the perms of a verb alone, with PATCH, adding no version", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const versions = server.obj(FIRST_ROOM).verbs.fumble.history.length;
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    const verbs = within(room).getByRole("region", { name: "Verbs" });
    await userEvent.click(within(verbs).getByRole("button", { name: `Change perms of #${FIRST_ROOM}.fumble on The First Room` }));
    const editor = within(verbs).getByRole("group", { name: `Perms of #${FIRST_ROOM}.fumble on The First Room` });
    await userEvent.click(within(editor).getByRole("checkbox", { name: /^r / }));
    await userEvent.click(within(editor).getByRole("button", { name: "Save perms" }));
    await waitFor(() =>
      expect(within(verbs).getByRole("button", { name: `Change perms of #${FIRST_ROOM}.fumble on The First Room` }).textContent).toBe("x"),
    );
    expect(sent(server, "PATCH", `/api/objects/${FIRST_ROOM}/verbs/fumble`).map((r) => r.body)).toEqual([
      { perms: "x" },
    ]);
    expect(sent(server, "PUT", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(0);
    expect(server.obj(FIRST_ROOM).verbs.fumble).toMatchObject({ perms: "x" });
    expect(server.obj(FIRST_ROOM).verbs.fumble.history).toHaveLength(versions);
  });

  it("changes the perms of a verb by saving it as it is, with them, where the server has no PATCH", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    withoutRoutes(server, /\/verbs\/fumble$/, "PATCH");
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    const verbs = within(room).getByRole("region", { name: "Verbs" });
    await userEvent.click(within(verbs).getByRole("button", { name: `Change perms of #${FIRST_ROOM}.fumble on The First Room` }));
    const editor = within(verbs).getByRole("group", { name: `Perms of #${FIRST_ROOM}.fumble on The First Room` });
    await userEvent.click(within(editor).getByRole("checkbox", { name: /^r / }));
    await userEvent.click(within(editor).getByRole("button", { name: "Save perms" }));
    await waitFor(() => expect(sent(server, "PUT", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(1));
    expect(sent(server, "PATCH", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(1);
    expect(sent(server, "PUT", `/api/objects/${FIRST_ROOM}/verbs/fumble`)[0].body).toEqual({
      source: server.obj(FIRST_ROOM).verbs.fumble.source,
      commands: ["fumble"],
      perms: "x",
    });
    expect(server.obj(FIRST_ROOM).verbs.fumble.perms).toBe("x");
    await waitFor(() =>
      expect(within(verbs).getByRole("button", { name: `Change perms of #${FIRST_ROOM}.fumble on The First Room` }).textContent).toBe("x"),
    );
    // Fallback reads current source/commands via GET, saves via PUT, then refreshes.
    expect(server.log.filter((l) => l.endsWith(`/api/objects/${FIRST_ROOM}/verbs/fumble`))).toEqual([
      `PATCH /api/objects/${FIRST_ROOM}/verbs/fumble`,
      `GET /api/objects/${FIRST_ROOM}/verbs/fumble`,
      `PUT /api/objects/${FIRST_ROOM}/verbs/fumble`,
      `GET /api/objects/${FIRST_ROOM}/verbs/fumble`,
    ]);
  });

  it("offers to change perms only to whoever may", async () => {
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    expect(within(room).queryAllByRole("button", { name: /^Change perms of/ })).toEqual([]);
    await userEvent.click(within(room).getByRole("button", { name: `#${ROCK} a grey rock` }));
    const rock = await view(`a grey rock (#${ROCK})`);
    expect(within(rock).queryAllByRole("button", { name: /^Change perms of/ })).toEqual([]);
  });

  it("recycles what the player owns, once they say so, and shows where it was", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const onRecycled = vi.fn();
    const { pet, article } = await showPet(server, onRecycled);
    await userEvent.click(await recycleIn(article));
    expect(confirm).toHaveBeenCalledWith(`Recycle Tibbles #${pet.id}? You can't undo this.`);
    expect(sent(server, "DELETE", `/api/objects/${pet.id}`)).toHaveLength(0);
    expect(within(article).queryByRole("group", { name: "More for Tibbles" })).toBeNull();

    confirm.mockReturnValue(true);
    await userEvent.click(await recycleIn(article));
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    expect(sent(server, "DELETE", `/api/objects/${pet.id}`)).toHaveLength(1);
    expect(server.objects.has(pet.id)).toBe(false);
    expect(onRecycled).toHaveBeenCalledWith(expect.objectContaining({ id: pet.id, name: "Tibbles" }));
    expect(within(room).queryByRole("button", { name: `#${pet.id} Tibbles` })).toBeNull();
    expect(screen.getByRole("button", { name: "Back" })).toHaveProperty("disabled", true);
  });

  it("says why it will not recycle what has children", async () => {
    const server = mockServer({ loggedIn: "alice" });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const pet = make(server, { parent: PET, name: "Tibbles", where: "inventory" });
    make(server, { parent: pet.id, name: "Kitten", where: "inventory" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    await userEvent.click(await screen.findByRole("button", { name: `#${pet.id} Tibbles` }));
    const article = await view(`Tibbles (#${pet.id})`);
    await userEvent.click(await recycleIn(article));
    expect((await within(article).findByRole("alert")).textContent).toBe(
      "Not recycled: Tibbles has children. Recycle them or give them another parent first.",
    );
    expect(server.objects.has(pet.id)).toBe(true);
  });

  it("offers to recycle only what the player owns, and not the player", async () => {
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    expect(screen.queryByRole("button", { name: "More actions" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Recycle" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: `#${ALICE} Alice` }));
    await view(`Alice (#${ALICE})`);
    expect(screen.queryByRole("button", { name: "More actions" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Recycle" })).toBeNull();
  });
});

describe("ObjectBrowser, for properties no prototype declares", () => {
  const values: Record<string, Value> = {
    motto: "Carpe diem.",
    blank: "",
    age: 30,
    awake: true,
    pending: null,
    friends: ["Bob", "Carol"],
    scores: { chess: 3 },
    pet: { __obj__: ROCK },
    story: "Once upon a time.\nThe end.",
    essay: "x".repeat(LONG_TEXT + 1),
  };

  /** Populates Alice with one property of each value type and renders her object view. */
  async function showAlice(server: MockServer, onOpenText?: (request: TextRequest) => void) {
    for (const [name, value] of Object.entries(values)) {
      server.obj(ALICE).props[name] = { value, owner: ALICE, perms: "rw", defines: true };
    }
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} onOpenText={onOpenText} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    return view(`Alice (#${ALICE})`);
  }

  /** Returns the value table cell for property `name`. */
  function cell(article: HTMLElement, name: string): HTMLElement {
    const rows = within(within(article).getByRole("table")).getAllByRole("row");
    const row = rows.find((r) => r.querySelector("th code")?.textContent === name);
    if (!row) throw new Error(`no row for ${name}`);
    return row.querySelectorAll("td")[0] as HTMLElement;
  }

  const edit = (name: string) => userEvent.click(screen.getByRole("button", { name: `Edit ${name}` }));
  const control = (name: string) => screen.getByLabelText(`Value of ${name}`) as HTMLInputElement;
  const puts = (server: MockServer, name: string) =>
    sent(server, "PUT", `/api/objects/${ALICE}/props/${name}`).map((r) => r.body);

  it("shows each value as what it is: text with no quotes, null as a marker, an object as a chip", async () => {
    const alice = await showAlice(mockServer({ loggedIn: "alice" }), vi.fn());
    await waitFor(() => expect(cell(alice, "pet").textContent).toBe(`#${ROCK} a grey rock`));
    // Each row has an inline edit icon, an editor-pane icon for text/list/dict values, and a "…" menu (for Declare).
    const icons = (name: string) =>
      [...cell(alice, name).querySelectorAll(".icon-button")].map((b) => b.getAttribute("aria-label"));
    expect(Object.keys(values).map((name) => [name, cell(alice, name).textContent, ...icons(name)])).toEqual([
      ["motto", "Carpe diem.", "Edit motto", "Open motto in the editor", "More for motto"],
      ["blank", "empty", "Edit blank", "Open blank in the editor", "More for blank"],
      ["age", "30", "Edit age", "More for age"],
      ["awake", "true", "Edit awake", "More for awake"],
      ["pending", "null", "Edit pending", "More for pending"],
      ["friends", "BobCarol", "Edit friends", "Open friends in the editor", "More for friends"],
      ["scores", "chess3", "Edit scores", "Open scores in the editor", "More for scores"],
      ["pet", `#${ROCK} a grey rock`, "Edit pet", "More for pet"],
      // Multiline or long strings default to opening in the editor pane, with an explicit inline-edit icon.
      ["story", "Once upon a time.2 lines", "Edit story here", "Edit story", "More for story"],
      ["essay", "x".repeat(LONG_TEXT + 1), "Edit essay here", "Edit essay", "More for essay"],
    ]);
    expect(cell(alice, "story").querySelector("[title]")?.getAttribute("title")).toBe(values.story);
  });

  it("edits each kind of value with a control for it, and saves a value of that kind", async () => {
    const server = mockServer({ loggedIn: "alice" });
    await showAlice(server);

    await edit("age");
    expect([control("age").tagName, control("age").type, control("age").value]).toEqual(["INPUT", "number", "30"]);
    await userEvent.clear(control("age"));
    await userEvent.type(control("age"), "31.5{Enter}");
    await waitFor(() => expect(puts(server, "age")).toEqual([{ value: 31.5 }]));

    await edit("awake");
    expect([control("awake").type, control("awake").checked]).toEqual(["checkbox", true]);
    await userEvent.click(control("awake"));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts(server, "awake")).toEqual([{ value: false }]));

    await edit("friends");
    const item = (n: number) => screen.getByLabelText(`Item ${n} of friends`) as HTMLTextAreaElement;
    expect([item(1).value, item(2).value]).toEqual(["Bob", "Carol"]);
    await userEvent.click(screen.getByRole("button", { name: "Remove item 2" }));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts(server, "friends")).toEqual([{ value: ["Bob"] }]));

    await edit("scores");
    expect((screen.getByLabelText("Key 1 of scores") as HTMLInputElement).value).toBe("chess");
    await userEvent.clear(screen.getByLabelText("Value 1 of scores"));
    await userEvent.type(screen.getByLabelText("Value 1 of scores"), "4");
    await userEvent.click(screen.getByRole("button", { name: "Add entry" }));
    await userEvent.type(screen.getByLabelText("Key 2 of scores"), "go");
    await userEvent.type(screen.getByLabelText("Value 2 of scores"), "1{Enter}");
    await waitFor(() => expect(puts(server, "scores")).toEqual([{ value: { chess: 4, go: 1 } }]));

    await edit("pet");
    const form = screen.getByRole("form", { name: "Change pet" });
    expect(control("pet").type).toBe("search");
    expect(await within(form).findByRole("button", { name: `#${ROCK} a grey rock` })).toBeDefined();
    await userEvent.type(control("pet"), `#${FIRST_ROOM}{Enter}`);
    expect(await within(form).findByRole("button", { name: `#${FIRST_ROOM} The First Room` })).toBeDefined();
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts(server, "pet")).toEqual([{ value: { __obj__: FIRST_ROOM } }]));
    expect(screen.queryByRole("form", { name: "Change pet" })).toBeNull();
  });

  it("sets null to a value of the kind chosen", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const alice = await showAlice(server);
    await edit("pending");
    expect(within(screen.getByRole("form", { name: "Change pending" })).getByText("null")).toBeDefined();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Set pending to" }), "number");
    await userEvent.type(control("pending"), "5{Enter}");
    await waitFor(() => expect(puts(server, "pending")).toEqual([{ value: 5 }]));
    await waitFor(() => expect(cell(alice, "pending").textContent).toBe("5"));
    expect(within(cell(alice, "pending")).getByRole("button", { name: "Edit pending" })).toBeDefined();
  });

  it("edits any value as JSON, to change its kind", async () => {
    const server = mockServer({ loggedIn: "alice" });
    await showAlice(server);
    await edit("motto");
    await userEvent.click(screen.getByRole("button", { name: "as JSON" }));
    expect(control("motto").value).toBe('"Carpe diem."');
    await userEvent.clear(control("motto"));
    await userEvent.type(control("motto"), "null");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts(server, "motto")).toEqual([{ value: null }]));
  });

  it("says why a value will not do, and sends nothing", async () => {
    const server = mockServer({ loggedIn: "alice" });
    await showAlice(server);
    await edit("friends");
    await userEvent.click(screen.getByRole("button", { name: "as JSON" }));
    expect(control("friends").value).toBe('["Bob","Carol"]');
    await userEvent.clear(control("friends"));
    await userEvent.paste('["Bob",');
    expect(screen.getByRole("alert").textContent).toMatch(/^That is not JSON/);
    expect(control("friends").getAttribute("aria-invalid")).toBe("true");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));

    await edit("age");
    await userEvent.clear(control("age"));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByRole("alert").textContent).toBe("That is not a number, such as 2.5.");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByLabelText("Value of age")).toBeNull();
    expect(server.requests.filter((r) => r.method === "PUT")).toEqual([]);
  });

  it("shows the server's refusal, and keeps what was typed", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) =>
      method === "PUT" ? [403, { error: "You can't change that property." }] : handle(method, url, body),
    );
    await showAlice(server);
    await edit("motto");
    await userEvent.clear(control("motto"));
    await userEvent.type(control("motto"), "Seize it.{Enter}");
    expect((await screen.findByRole("alert")).textContent).toBe("You can't change that property.");
    expect(control("motto").value).toBe("Seize it.");
  });

  it("opens text of several lines, or a long one, in the editor pane, and reads what it may not change", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ROCK).props.note = { value: "Smooth.\nCold.", owner: 2, perms: "r", defines: true };
    const onOpenText = vi.fn();
    await showAlice(server, onOpenText);
    await edit("story");
    await edit("essay");
    expect(screen.queryByLabelText("Value of story")).toBeNull();
    expect(onOpenText.mock.calls).toEqual([[{ object: ALICE, prop: "story" }], [{ object: ALICE, prop: "essay" }]]);
    await edit("motto"); // short text edits inline
    expect(control("motto")).toBeDefined();

    await userEvent.click(screen.getAllByRole("button", { name: `#${FIRST_ROOM} The First Room` })[0]);
    await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
    await view(`a grey rock (#${ROCK})`);
    await userEvent.click(screen.getByRole("button", { name: "Read note" }));
    expect(onOpenText).toHaveBeenLastCalledWith({ object: ROCK, prop: "note" });
  });

  it("edits long text in place where there is no editor pane", async () => {
    const server = mockServer({ loggedIn: "alice" });
    await showAlice(server);
    await edit("story");
    expect(control("story").value).toBe(values.story);
    expect(screen.queryByRole("button", { name: /in the editor$/ })).toBeNull();
  });

  it("opens any text in the editor pane, however short, and long text in place too", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const onOpenText = vi.fn();
    await showAlice(server, onOpenText);
    await userEvent.click(screen.getByRole("button", { name: "Open motto in the editor" }));
    await userEvent.click(screen.getByRole("button", { name: "Open blank in the editor" }));
    expect(onOpenText.mock.calls).toEqual([[{ object: ALICE, prop: "motto" }], [{ object: ALICE, prop: "blank" }]]);
    await userEvent.click(screen.getByRole("button", { name: "Edit story here" }));
    expect(control("story").value).toBe(values.story);
    expect(onOpenText).toHaveBeenCalledTimes(2);
    // Numbers, booleans, null, and object references are edited inline only.
    for (const name of ["age", "awake", "pending", "pet"]) {
      expect(screen.queryByRole("button", { name: `Open ${name} in the editor` })).toBeNull();
    }
  });

  it("opens a list or a dict in the editor pane as JSON, and what it may only read too", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ROCK).props.ranks = { value: ["page", "squire"], owner: 2, perms: "r", defines: true };
    const onOpenText = vi.fn();
    await showAlice(server, onOpenText);
    await userEvent.click(screen.getByRole("button", { name: "Open friends in the editor" }));
    await userEvent.click(screen.getByRole("button", { name: "Open scores in the editor" }));

    await userEvent.click(screen.getAllByRole("button", { name: `#${FIRST_ROOM} The First Room` })[0]);
    await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
    await view(`a grey rock (#${ROCK})`);
    expect(screen.queryByRole("button", { name: "Edit ranks" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Open ranks in the editor" }));
    expect(onOpenText.mock.calls).toEqual([
      [{ object: ALICE, prop: "friends", json: true }],
      [{ object: ALICE, prop: "scores", json: true }],
      [{ object: ROCK, prop: "ranks", json: true }],
    ]);
  });
});

describe("ObjectBrowser, fertile and the gallery", () => {
  /** Returns the `<dd>` element for metadata entry `name`. */
  const fact = (article: HTMLElement, name: string) =>
    within(article).getByText(name).nextElementSibling as HTMLElement;

  /** Creates Alice's lamp in her inventory and navigates to it. */
  async function showLamp(server: MockServer, me: Me = alice) {
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    render(<ObjectBrowser me={me} onOpenVerb={vi.fn()} />);
    await searchAndChoose("lamp", `a lamp #${lamp.id}`);
    return { lamp, article: await view(`a lamp (#${lamp.id})`) };
  }

  it("makes what the player owns fertile, or not, with PATCH", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { lamp, article } = await showLamp(server);
    const fertile = within(fact(article, "Flags")).getByRole("checkbox", { name: "Fertile" });
    expect(fertile).toHaveProperty("checked", false);
    await userEvent.click(fertile);
    await waitFor(() => expect(server.obj(lamp.id).fertile).toBe(true));
    await waitFor(() => expect(sent(server, "GET", `/api/objects/${lamp.id}`).length).toBeGreaterThan(1));
    expect(within(fact(article, "Flags")).getByRole("checkbox", { name: "Fertile" })).toHaveProperty("checked", true);
    await userEvent.click(within(fact(article, "Flags")).getByRole("checkbox", { name: "Fertile" }));
    await waitFor(() => expect(server.obj(lamp.id).fertile).toBe(false));
    expect(sent(server, "PATCH", `/api/objects/${lamp.id}`).map((r) => r.body)).toEqual([
      { fertile: true },
      { fertile: false },
    ]);
  });

  it("shows the flags of what the player may not change as text", async () => {
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findAllByRole("button", { name: `#${ROOM} Generic Room` }).then((b) => b[0]));
    const room = await view(`Generic Room (#${ROOM})`);
    expect(fact(room, "Flags").textContent).toBe("fertile");
    expect(within(room).queryByRole("checkbox", { name: "Fertile" })).toBeNull();
  });

  it("lets a wizard change whether anything is fertile", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    await userEvent.click(within(fact(room, "Flags")).getByRole("checkbox", { name: "Fertile" }));
    await waitFor(() => expect(server.obj(FIRST_ROOM).fertile).toBe(true));
  });

  it("says why it was not changed, and shows it as it was", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { lamp, article } = await showLamp(server);
    server.obj(lamp.id).owner = 2; // transferred to Merlin concurrently
    await userEvent.click(within(fact(article, "Flags")).getByRole("checkbox", { name: "Fertile" }));
    expect((await within(article).findByRole("alert")).textContent).toBe(
      "Not changed: You can't change the flags of a lamp.",
    );
    expect(within(fact(article, "Flags")).getByRole("checkbox", { name: "Fertile" })).toHaveProperty("checked", false);
  });

  it("says beside gallery that a fertile object with gallery true appears in the gallery", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    server.obj(lamp.id).props.gallery = { value: true, owner: ALICE, perms: "rc", defines: true };
    const { article } = await showLampAgain(lamp.id);
    const note = () => within(row(article, "gallery")).getByText(/^A fertile object with gallery true/).textContent;
    expect(note()).toBe(
      "A fertile object with gallery true appears in the gallery. This one is not fertile, so only its owner and wizards find it there.",
    );
    await userEvent.click(within(fact(article, "Flags")).getByRole("checkbox", { name: "Fertile" }));
    await waitFor(() =>
      expect(note()).toBe("A fertile object with gallery true appears in the gallery. This one does."),
    );
    expect(within(row(article, "weight")).queryByText(/gallery/)).toBeNull();
  });

  it("says beside a gallery true it inherits that it doesn't count, until the object has its own", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    server.obj(lamp.id).props.gallery = { value: true, owner: ALICE, perms: "rc", defines: true };
    const small = make(server, { parent: lamp.id, name: "a small lamp", where: "inventory" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await searchAndChoose(`#${small.id}{Enter}`, `a small lamp #${small.id}`);
    const article = await view(`a small lamp (#${small.id})`);
    await unfoldInherited(article);
    const note = () => within(row(article, "gallery")).getByText(/^A fertile object with gallery true/).textContent;
    const what = "A fertile object with gallery true appears in the gallery.";
    // Inherited `gallery = true` does not list the child in the gallery.
    await waitFor(() =>
      expect(note()).toBe(
        `${what} This one inherits true, which doesn't count. To offer it, set it to true here and make it fertile.`,
      ),
    );
    expect(within(row(article, "gallery")).getByText("true")).toBeDefined();
    await userEvent.click(within(fact(article, "Flags")).getByRole("checkbox", { name: "Fertile" }));
    await waitFor(() =>
      expect(note()).toBe(`${what} This one inherits true, which doesn't count. Set it to true here to offer it.`),
    );
    // Setting an own `gallery = true` lists the child in the gallery.
    await userEvent.click(within(row(article, "gallery")).getByRole("button", { name: "Edit gallery" }));
    const change = within(article).getByRole("form", { name: "Change gallery" });
    await userEvent.click(within(change).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(note()).toBe(`${what} This one does.`));
    expect(sent(server, "PUT", `/api/objects/${small.id}/props/gallery`).map((r) => r.body)).toEqual([
      { value: true },
    ]);
  });

  it("says only the rule beside a gallery true on what the player can't make things from", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ROCK).props.gallery = { value: true, owner: MERLIN, perms: "rc", defines: true };
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
    const article = await view(`a grey rock (#${ROCK})`);
    // Non-fertile object owned by another player shows only the general gallery rule.
    expect(within(row(article, "gallery")).getByText(/^A fertile object/).textContent).toBe(
      "A fertile object with gallery true appears in the gallery. Only its own value counts.",
    );
  });

  /** Navigates to object `id` and expands its inherited properties. */
  async function showLampAgain(id: number) {
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await searchAndChoose(`#${id}{Enter}`, `a lamp #${id}`);
    const article = await view(`a lamp (#${id})`);
    await unfoldInherited(article);
    return { article };
  }

  /** Returns the table row for property `name`. */
  function row(article: HTMLElement, name: string): HTMLElement {
    const found = within(within(article).getByRole("table"))
      .getAllByRole("row")
      .find((r) => r.querySelector("th code")?.textContent === name);
    if (!found) throw new Error(`no row for ${name}`);
    return found;
  }
});

describe("ObjectBrowser, rows of chips", () => {
  const fact = (article: HTMLElement, name: string) =>
    within(article).getByText(name, { selector: "dt" }).nextElementSibling as HTMLElement;

  /** Extracts row and column gaps from a CSS rule's declarations. */
  function gaps(declarations: Record<string, string>): { row?: string; column?: string } {
    const [row, column = row] = declarations.gap?.split(/\s+/) ?? [];
    return { row: declarations["row-gap"] ?? row, column: declarations["column-gap"] ?? column };
  }
  const none = (length: string | undefined) => length !== undefined && /^0[a-z%]*$/.test(length);
  /** Returns declarations for an exact standalone CSS rule matching `selector`. */
  const ruleFor = (css: string, selector: string) => cssRules(css).find((r) => r.selector === selector)!.declarations;

  it("keeps the lines of a row of chips apart, as its chips are, in the stylesheets", async () => {
    const css = await stylesheet("ObjectBrowser.module.css");
    const row = ruleFor(css, ".inline");
    expect(row).toMatchObject({ display: "flex", "flex-wrap": "wrap", gap: "0.35rem" });
    expect(gaps(row)).toEqual({ row: "0.35rem", column: "0.35rem" });
    // Matches the gap used by console exit chips.
    expect(cssRule(await stylesheet("Console.module.css"), ".exitsRow").gap).toBe(row.gap);
    // Rows with trailing Remove buttons increase horizontal spacing while preserving vertical spacing.
    expect(cssRule(css, ".inline:has(> li > :global(.icon-button))")).toEqual({ "column-gap": "0.75rem" });
    // Verify no container rule for .inline or .chipRow resets either gap axis to zero.
    const rules = cssRules(css).filter((r) => /^\.(inline|chipRow)(?![\w-])(?!\s)/.test(r.selector));
    expect(rules.map((r) => r.selector)).toEqual([".inline", ".inline:has(> li > :global(.icon-button))", ".chipRow"]);
    expect(ruleFor(css, ".chipRow")).toMatchObject({ display: "flex", "flex-wrap": "wrap", gap: "0.35rem 0.5rem" });
    for (const { selector, declarations } of rules) {
      const { row: down, column: across } = gaps(declarations);
      expect([none(down), none(across)], selector).toEqual([false, false]);
    }
    // Property-table list items also keep non-zero gaps on both axes.
    const items = gaps(cssRule(await stylesheet("ValueView.module.css"), ".items"));
    expect([none(items.row), none(items.column), items.row !== undefined]).toEqual([false, false, true]);
  });

  it("gives every row of chips in an object's view the class that keeps its lines apart", async () => {
    mockServer({ loggedIn: "alice", roomEvents: true });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    const contents = within(fact(room, "Contents")).getByRole("list");
    expect(within(contents).getAllByRole("listitem")).toHaveLength(3);
    expect(contents.className).toBe(styles.inline);
    // Room exits render as a vertical list of lines rather than an inline chip row.
    expect(within(room).getByRole("list", { name: "Exits of The First Room" }).className).toBe(styles.lines);
    await userEvent.click(within(fact(room, "Parent")).getByRole("button", { name: `#${ROOM} Generic Room` }));
    const generic = await view(`Generic Room (#${ROOM})`);
    const children = within(fact(generic, "Children")).getByRole("list");
    expect(within(children).getAllByRole("listitem").length).toBeGreaterThan(1);
    expect(children.className).toBe(styles.inline);
  });

  // jsdom does not run CSS layout, so check the truncation rules directly (verified visually in Chromium).
  it("keeps a long chip within the view, cut short with an ellipsis, in the stylesheets", async () => {
    const css = await stylesheet("ObjectBrowser.module.css");
    // Constrain rows and items to their container width.
    const narrow = { "min-width": "0", "max-width": "100%" };
    expect(ruleFor(css, ".inline li")).toMatchObject(narrow);
    expect(ruleFor(await stylesheet("ValueView.module.css"), ".items > li")).toMatchObject(narrow);
    expect(ruleFor(css, ".inline")).toMatchObject(narrow);
    // Keep the Remove button fixed-width so the chip label truncates instead.
    expect(ruleFor(css, ".inline li > :global(.icon-button)")).toEqual({ flex: "none" });
    // Prevent grid columns and fact rows from expanding past the viewport width.
    expect(ruleFor(css, ".object")["grid-template-columns"]).toBe("minmax(0, 1fr)");
    expect(ruleFor(css, ".factLine")["max-width"]).toBe("100%");
    expect(ruleFor(css, ".leads")["max-width"]).toBe("100%");
    // Chip stays single-line with ellipsis truncation down to the minimum control width (global.css).
    const chip = await stylesheet("ObjChip.module.css");
    expect(ruleFor(chip, ".chip")).toMatchObject({
      "min-width": "var(--control-min)",
      "max-width": "100%",
      "white-space": "nowrap",
    });
    expect(ruleFor(chip, ".name")).toMatchObject({ "min-width": "0", overflow: "hidden", "text-overflow": "ellipsis" });
  });

  it("gives a chip with a long name all of it in its title, its name in the part cut short", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const name = `a lamp ${"with a name much too long for the pane ".repeat(3).trim()}`;
    const lamp = make(server, { parent: THING, name, where: "inventory" });
    const wick = make(server, { parent: lamp.id, name: "a wick", where: "nowhere" });
    server.obj(wick.id).location = lamp.id;
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} start={wick.id} />);
    const article = await view(`a wick (#${wick.id})`);
    for (const fact of ["Parent", "Location"]) {
      const chip = within(within(article).getByText(fact, { selector: "dt" }).nextElementSibling as HTMLElement)
        .getAllByRole("button")[0];
      expect(chip.title).toBe(`${name} (#${lamp.id})`);
      expect(chip.querySelector(`.${chipStyles.name}`)?.textContent).toBe(name);
    }
    await userEvent.click(within(article).getAllByRole("button", { name: `#${lamp.id} ${name}` })[0]);
    const shown = await view(`${name} (#${lamp.id})`);
    const child = within(within(shown).getByRole("list", { name: `Children of ${name}` })).getByRole("button");
    expect(child.title).toBe(`a wick (#${wick.id})`);
    expect(child.closest("li")?.parentElement?.className).toBe(styles.inline);
  });

  /** Creates Merlin's lamp with `count` child objects placed inside it, renders it, and returns its chip labels. */
  async function lampWith(count: number) {
    const server = mockServer({ loggedIn: "merlin" });
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    const made = Array.from({ length: count }, (_, i) => {
      const child = make(server, { parent: lamp.id, name: `lamp ${i + 1}`, where: "nowhere" });
      server.obj(child.id).location = lamp.id;
      return child;
    });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} start={lamp.id} />);
    const names = made.map((m) => `#${m.id} ${m.name}`);
    return { server, lamp, made, names, article: await view(`a lamp (#${lamp.id})`) };
  }

  /** Returns button text for all chips in the named list. */
  const chips = (article: HTMLElement, name: string) =>
    within(within(article).getByRole("list", { name }))
      .getAllByRole("listitem")
      .map((li) => li.querySelector("button")?.textContent);
  /** Returns the fold/unfold toggle button for metadata row `name`, if present. */
  const fold = (article: HTMLElement, name: string) =>
    within(fact(article, name)).queryByRole("button", { name: /^… and \d+ more$|^Show fewer$/ });

  it("shows a row of a dozen chips whole, with no button after them", async () => {
    expect(CHIPS_SHOWN).toBe(12);
    const { names, article } = await lampWith(12);
    expect(chips(article, "Children of a lamp")).toEqual(names);
    expect(chips(article, "Contents of a lamp")).toEqual(names);
    expect([fold(article, "Children"), fold(article, "Contents")]).toEqual([null, null]);
    expect(within(fact(article, "Children")).getAllByRole("button")).toHaveLength(12);
  });

  it("folds a row of more to its first dozen, then unfolds it to all, and folds it again", async () => {
    const { names, article } = await lampWith(35);
    const list = within(article).getByRole("list", { name: "Children of a lamp" });
    expect(chips(article, "Children of a lamp")).toEqual(names.slice(0, 12));
    const more = fold(article, "Children")!;
    expect(more.textContent).toBe("… and 23 more");
    expect(list.nextElementSibling).toBe(more);
    expect([more.tagName, more.getAttribute("type"), more.getAttribute("aria-expanded")]).toEqual([
      "BUTTON",
      "button",
      "false",
    ]);
    expect(more.getAttribute("aria-controls")).toBe(list.id);
    await userEvent.click(more);
    expect(chips(article, "Children of a lamp")).toEqual(names);
    expect([more.textContent, more.getAttribute("aria-expanded")]).toEqual(["Show fewer", "true"]);
    expect(list.nextElementSibling).toBe(more);
    await userEvent.click(more);
    expect(chips(article, "Children of a lamp")).toEqual(names.slice(0, 12));
    expect([more.textContent, more.getAttribute("aria-expanded")]).toEqual(["… and 23 more", "false"]);
  });

  it("is reached with the keyboard after the row's last chip shown, and pressed with Enter or Space", async () => {
    const { article } = await lampWith(35);
    const list = within(article).getByRole("list", { name: "Children of a lamp" });
    within(list).getAllByRole("button").at(-1)!.focus();
    await userEvent.tab();
    const more = fold(article, "Children")!;
    expect(document.activeElement).toBe(more);
    await userEvent.keyboard("{Enter}");
    expect(within(list).getAllByRole("listitem")).toHaveLength(35);
    expect(document.activeElement).toBe(more);
    await userEvent.keyboard(" ");
    expect(within(list).getAllByRole("listitem")).toHaveLength(12);
    expect(more.textContent).toBe("… and 23 more");
  });

  it("unfolds one row alone, for as long as its view shows the one object", async () => {
    const { server, lamp, made, names, article } = await lampWith(35);
    await userEvent.click(fold(article, "Children")!);
    expect([fold(article, "Children")?.textContent, fold(article, "Contents")?.textContent]).toEqual([
      "Show fewer",
      "… and 23 more",
    ]);
    // Refreshing the same object preserves the expanded state.
    const asked = sent(server, "GET", `/api/objects/${lamp.id}`).length;
    await userEvent.click(within(article).getByRole("button", { name: /^Refresh / }));
    await waitFor(() => expect(sent(server, "GET", `/api/objects/${lamp.id}`).length).toBeGreaterThan(asked));
    expect(chips(article, "Children of a lamp")).toEqual(names);
    // Navigating away and back resets the row to collapsed.
    await userEvent.click(within(fact(article, "Children")).getByRole("button", { name: names[0] }));
    await view(`lamp 1 (#${made[0].id})`);
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    const again = await view(`a lamp (#${lamp.id})`);
    expect(chips(again, "Children of a lamp")).toEqual(names.slice(0, 12));
    expect(fold(again, "Children")?.textContent).toBe("… and 23 more");
  });

  it("folds each row of chips alike: a player's features, a lock's keys and a room's exits", async () => {
    const server = mockServer({ loggedIn: "merlin", roomEvents: true });
    const pebbles = Array.from({ length: 14 }, (_, i) =>
      make(server, { parent: THING, name: `a pebble ${i + 1}`, where: "inventory" }),
    );
    const refs = pebbles.map((p) => ({ __obj__: p.id }));
    const wizard = server.obj(merlin.player);
    wizard.props.features = { value: refs, owner: merlin.player, perms: "rc", defines: false };
    wizard.props.key = { value: refs, owner: merlin.player, perms: "rc", defines: true };
    for (let i = 1; i <= 13; i++) {
      const door = make(server, { parent: server.exitPrototype(), name: `door ${i}`, where: "nowhere" });
      server.exits.get(FIRST_ROOM)!.push({ direction: `way${i}`, id: door.id, to: null });
    }
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} start={merlin.player} />);
    const article = await view(`Merlin (#${merlin.player})`);
    const features = within(article).getByRole("region", { name: "Features" });
    const lock = fact(article, "Lock");
    for (const [scope, name] of [
      [fact(article, "Contents"), "Contents of Merlin"],
      [features, "Features of Merlin"],
      [lock, "Keys of Merlin"],
    ] as const) {
      expect(within(within(scope).getByRole("list", { name })).getAllByRole("listitem"), name).toHaveLength(12);
      expect(within(scope).getByRole("button", { name: "… and 2 more" })).toBeDefined();
    }
    // Collapsed features become removable once expanded.
    const last = `Remove #${pebbles[13].id} a pebble 14 from the features`;
    expect(within(features).queryByRole("button", { name: last })).toBeNull();
    await userEvent.click(within(features).getByRole("button", { name: "… and 2 more" }));
    expect(within(features).getByRole("button", { name: last })).toBeDefined();
    // Selected keys in the Lock editor also fold as a chip row.
    await userEvent.click(within(lock).getByRole("button", { name: "Change the lock of Merlin" }));
    const form = within(article).getByRole("form", { name: "The lock of Merlin" });
    expect(within(within(form).getByRole("list", { name: "Keys chosen" })).getAllByRole("listitem")).toHaveLength(12);
    expect(within(form).getByRole("button", { name: "… and 2 more" })).toBeDefined();

    // Room exits fold identically and expose all Remove buttons when expanded.
    await userEvent.click(within(fact(article, "Location")).getByRole("button", { name: /The First Room$/ }));
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    const exits = within(room).getByRole("region", { name: "Exits" });
    const ways = within(exits).getByRole("list", { name: "Exits of The First Room" });
    expect(within(ways).getAllByRole("listitem")).toHaveLength(12);
    await userEvent.click(within(exits).getByRole("button", { name: "… and 2 more" }));
    expect(within(ways).getAllByRole("button", { name: /^Remove / })).toHaveLength(14);
  });
});

describe("galleryNote", () => {
  const what = "A fertile object with gallery true appears in the gallery.";

  it("says what gallery does, and whether it puts this object there, by its own value", () => {
    expect(galleryNote(false, true, true)).toBe(what);
    expect(galleryNote(false, true, false)).toBe(what);
    expect(galleryNote(undefined, true, null)).toBe(what);
    expect(galleryNote(true, true, true)).toBe(`${what} This one does.`);
    expect(galleryNote(true, false, true)).toBe(
      `${what} This one is not fertile, so only its owner and wizards find it there.`,
    );
  });

  it("says that a true it inherits doesn't count, and how to offer it", () => {
    expect(galleryNote(true, true, false)).toBe(
      `${what} This one inherits true, which doesn't count. Set it to true here to offer it.`,
    );
    expect(galleryNote(true, false, false)).toBe(
      `${what} This one inherits true, which doesn't count. To offer it, set it to true here and make it fertile.`,
    );
  });

  it("says only the rule where it is not known whether the value is its own", () => {
    expect(galleryNote(true, true, null)).toBe(`${what} Only its own value counts.`);
    expect(galleryNote(true, false, null)).toBe(`${what} Only its own value counts.`);
  });
});

// Overriding an inherited verb from the object view creates a pass-through copy on the object and opens it in the editor.
describe("ObjectBrowser, overriding an inherited verb", () => {
  const programmer: Me = { ...alice, grants: ["programmer"] };
  /** Returns the Verbs section for the displayed object `name`. */
  const verbsOf = async (name: string) => within(await view(name)).getByRole("region", { name: "Verbs" });

  it("gives the object the player's verb that passes everything on, inheriting its commands, with its perms, and opens it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const onOpenVerb = vi.fn();
    render(<ObjectBrowser me={programmer} onOpenVerb={onOpenVerb} />);
    await view(`The First Room (#${FIRST_ROOM})`);
    await userEvent.click(screen.getByRole("button", { name: `#${ALICE} Alice` }));
    const verbs = await verbsOf(`Alice (#${ALICE})`);
    const inherited = server.obj(PLAYER).verbs.inventory;
    // Override lives in the verb row's "…" menu, scoped to both the verb and displayed object to distinguish it from the editor pane's menu.
    const more = within(verbs).getByRole("button", { name: `More for #${PLAYER}.inventory on Alice` });
    expect([more.querySelector("svg")?.dataset.icon, more.title]).toEqual([
      "more",
      `More for #${PLAYER}.inventory: Override`,
    ]);
    const button = (await rowAction(verbs, `#${PLAYER}.inventory on Alice`, `Override #${PLAYER}.inventory`))!;
    expect([button.textContent, button.title]).toEqual([
      "Override",
      "Give Alice a verb of yours here that passes everything on to this one",
    ]);
    expect(button.className).toBe("menu-item");
    await userEvent.click(button);
    expect(within(verbs).queryByRole("group", { name: `More for #${PLAYER}.inventory on Alice` })).toBeNull();
    await waitFor(() => expect(onOpenVerb).toHaveBeenCalledWith({ object: ALICE, verb: "inventory" }));
    // The server generates the pass-through verb from the parent without the client sending source.
    expect(sent(server, "POST", `/api/objects/${ALICE}/verbs/inventory/override`).map((r) => r.body)).toEqual([{}]);
    expect(sent(server, "PUT", `/api/objects/${ALICE}/verbs/inventory`)).toEqual([]);
    const own = server.obj(ALICE).verbs.inventory;
    expect([own.owner, own.perms, own.commands, own.source]).toEqual([
      ALICE,
      inherited.perms,
      null, // inherits commands from the overridden verb
      mockPassThrough(inherited.source, "inventory", `#${PLAYER}.inventory`),
    ]);
    expect(own.source).toMatch(/\n {4}return inherited\(\)\n$/);
    expect(inherited.owner).not.toBe(ALICE);
    // After refresh, the verb is now Alice's own (no longer overridable) and the prototype verb is unchanged.
    await waitFor(() => expect(within(verbs).queryByRole("button", { name: /^More for #\d+\.inventory on Alice$/ })).toBeNull());
    expect(server.obj(PLAYER).verbs.inventory).toBe(inherited);
  });

  it("is offered only of a verb it inherits, to a programmer who may add verbs to it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ALICE).verbs.nap = { source: "def nap():\n    pass\n", commands: [], owner: ALICE, perms: "rx", history: [] };
    const { unmount } = render(<ObjectBrowser me={programmer} onOpenVerb={vi.fn()} />);
    // No override actions on objects Alice does not own.
    const room = await verbsOf(`The First Room (#${FIRST_ROOM})`);
    expect(within(room).queryAllByRole("button", { name: /^(Override|More for) / })).toEqual([]);
    // On her own object, inherited verbs offer Override but own verbs do not.
    await userEvent.click(screen.getByRole("button", { name: `#${ALICE} Alice` }));
    const hers = await verbsOf(`Alice (#${ALICE})`);
    const offered = within(hers).getAllByRole("button", { name: /^More for / });
    expect(offered.length).toBeGreaterThan(0);
    expect(offered.map((b) => b.getAttribute("aria-label"))).not.toContain(`More for #${ALICE}.nap on Alice`);
    for (const more of offered) {
      const verb = more.getAttribute("aria-label")!.slice("More for ".length, -" on Alice".length);
      expect(await rowAction(hers, `${verb} on Alice`, `Override ${verb}`)).not.toBeNull();
    }
    unmount();
    // Non-programmers see no override actions.
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    expect(
      within(await verbsOf(`Alice (#${ALICE})`)).queryAllByRole("button", { name: /^(Override|More for) / }),
    ).toEqual([]);
  });

  it("is a wizard's of anyone's object, and says why it was not done", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const onOpenVerb = vi.fn();
    render(<ObjectBrowser me={merlin} onOpenVerb={onOpenVerb} />);
    const verbs = await verbsOf(`The First Room (#${FIRST_ROOM})`);
    // Revoke Merlin's wizard status on the server so the override request fails.
    server.obj(2).wizard = false;
    server.grant(2);
    await userEvent.click((await rowAction(verbs, `#${ROOM}.look on The First Room`, `Override #${ROOM}.look`))!);
    expect((await within(verbs).findByRole("alert")).textContent).toBe(`Not overridden: ${notProgrammer(2)}`);
    expect(onOpenVerb).not.toHaveBeenCalled();
    expect(server.obj(FIRST_ROOM).verbs.look).toBeUndefined();
  });
});

// At fractional zoom levels, Chromium can expose a 1-device-pixel seam between the search bar and the sticky header
// where scrolled content peeks through. .top::after masks that seam with a 3px opaque overlay (1px border + 2px bg).
// Because jsdom does not render layout, this test verifies the CSS rules and DOM stacking order.
describe("ObjectBrowser, the seam under the search", () => {
  it("draws its rule again over the top of the view, with the background under it, above what scrolls", async () => {
    const css = await stylesheet("ObjectBrowser.module.css");
    const top = cssRule(css, ".top");
    expect(top).toMatchObject({ position: "relative", "z-index": "2", "border-bottom": "1px solid var(--rule)" });
    expect(cssRule(css, ".top::after")).toEqual({
      content: '""',
      position: "absolute",
      top: "100%", // aligns with the bottom of the padding box (top of the border)
      "inset-inline": "0",
      height: "3px", // 1px border plus 2px background cover (covers 1 device pixel at 0.5x zoom)
      background: "linear-gradient(var(--rule) 1px, var(--bg) 1px)",
      "pointer-events": "none",
    });
    // Stacks above the sticky header; the search popover shares z-index and paints on top via DOM order.
    const head = cssRule(css, ".objectHead");
    expect([head.position, Number(head["z-index"])]).toEqual(["sticky", 1]);
    expect(Number(top["z-index"])).toBeGreaterThan(Number(head["z-index"]));
    expect(cssRule(css, ".popover")["z-index"]).toBe(top["z-index"]);

    // Verify DOM order: search bar precedes the scrolling body container.
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const article = await view(`The First Room (#${FIRST_ROOM})`);
    const search = document.querySelector<HTMLElement>(`.${styles.top}`)!;
    expect(search.contains(await searchBox())).toBe(true);
    expect(search.nextElementSibling?.className).toBe(styles.body);
    const scroller = article.querySelector(`.${styles.objectHead}`)!.closest(`.${styles.view}`);
    expect(scroller?.parentElement).toBe(search.nextElementSibling);
  });
});
