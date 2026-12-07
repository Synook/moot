import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALICE, FIRST_ROOM, ROCK, THING, type MockServer } from "../../mock/server";
import { DECLARED_TYPES, objValue, type Me, type ObjId, type Value } from "../../moot";
import { make, mockServer, rowAction, searchAndChoose, sent, unfoldInherited } from "../../test/helpers";
import { declarationRows, declarationsOf, declaredTypeOf } from "./DeclarationsEditor";
import { ObjectBrowser } from "./ObjectBrowser";

const alice: Me = { login: "alice", player: ALICE, name: "Alice" };
const merlin: Me = { login: "merlin", player: 2, name: "Merlin" };

const LAMP_DECLARATIONS = {
  colour: { type: "str", description: "What colour it is.", default: "red" },
  lit: { type: "bool", description: "Whether it is lit." },
};

/**
 * Creates Alice's lamp with sample properties of each kind and optional `declarations`
 * (pass `null` to omit the property), then opens it in `ObjectBrowser`.
 */
async function showLamp(server: MockServer, declarations: Value | null = LAMP_DECLARATIONS, me = alice) {
  const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
  const own = (value: Value, perms = "rc") => ({ value, owner: ALICE, perms, defines: true });
  const props = server.obj(lamp.id).props;
  if (declarations !== null) props.declarations = own(declarations);
  props.brightness = own(3);
  props.glow = own(0.5);
  props.label = own("Lamp");
  props.story = own("Lit once.\nAnd again.");
  props.on = own(true);
  props.owners = own([objValue(ALICE)]);
  props.spare = own(null);
  render(<ObjectBrowser me={me} onOpenVerb={vi.fn()} />);
  await searchAndChoose("lamp", `a lamp #${lamp.id}`);
  const article = await screen.findByRole("article", { name: `a lamp (#${lamp.id})` });
  return { id: lamp.id, article };
}

const editor = () => screen.getByRole("form", { name: "Declarations of a lamp" });
const field = (label: string) => within(editor()).getByLabelText(label) as HTMLInputElement;
const click = (name: string) => userEvent.click(within(editor()).getByRole("button", { name }));
/** Returns the object's main property table (outer table when DeclarationsEditor is open). */
const props = (article: HTMLElement) => within(article).getAllByRole("table")[0];
const puts = (server: MockServer, id: ObjId) =>
  sent(server, "PUT", `/api/objects/${id}/props/declarations`).map((r) => r.body);

/** Extracts `[name, type, description, defaultValue]` tuples from each row in the editor. */
function rows() {
  return within(editor())
    .getAllByRole("row")
    .slice(1)
    .map((tr) => {
      const [name, description] = tr.querySelectorAll<HTMLInputElement>("td > input");
      const type = tr.querySelector("select")!.value;
      const fallback = tr.querySelector<HTMLInputElement>("[aria-label^='Default of']");
      const shown = fallback === null ? null : fallback.type === "checkbox" ? fallback.checked : fallback.value;
      return [name.value, type, description.value, shown];
    });
}

describe("The declarations editor", () => {
  it("edits an object's declarations as a table, a row for each, instead of as JSON", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { article } = await showLamp(server);
    // Property table summarizes each declaration as name -> type.
    const row = within(props(article)).getByRole("row", { name: /^declarations/ });
    expect(
      within(row)
        .getAllByRole("term")
        .map((t) => t.textContent),
    ).toEqual(["colour", "lit"]);
    expect(
      within(row)
        .getAllByRole("definition")
        .map((d) => d.textContent),
    ).toEqual(["str", "bool"]);

    await userEvent.click(within(row).getByRole("button", { name: "Edit declarations" }));
    expect(screen.queryByRole("form", { name: "Change declarations" })).toBeNull(); // Uses declarations editor, not dict editor.
    expect(
      within(editor())
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual(["Name", "Type", "Description", "Default", "Order"]);
    expect(rows()).toEqual([
      ["colour", "str", "What colour it is.", "red"],
      ["lit", "bool", "Whether it is lit.", null],
    ]);
    expect(document.activeElement).toBe(field("Name of declaration 1"));
    // Type dropdown matches server DECLARED_TYPES order.
    const types = within(field("Type of colour") as unknown as HTMLElement).getAllByRole("option");
    expect(types.map((o) => (o as HTMLOptionElement).value)).toEqual([...DECLARED_TYPES]);
    expect(types[0].textContent).toBe("str: a line of text");
    // Open-in-editor button is omitted when no text editor handler is provided.
    expect(within(row).queryByRole("button", { name: "Open declarations in the editor" })).toBeNull();
  });

  it("saves the whole dict with PUT, in the order of the rows, each default of its type", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { id, article } = await showLamp(server);
    await userEvent.click(within(article).getByRole("button", { name: "Edit declarations" }));

    await userEvent.clear(field("Description of colour"));
    await userEvent.type(field("Description of colour"), "Its colour.");
    await click("Give lit a default");
    expect(document.activeElement).toBe(field("Default of lit"));
    await userEvent.click(field("Default of lit"));
    await click("Add a declaration");
    expect(document.activeElement).toBe(field("Name of declaration 3"));
    await userEvent.type(field("Name of declaration 3"), "wattage");
    await userEvent.selectOptions(field("Type of wattage"), "int");
    await userEvent.type(field("Description of wattage"), "How much it draws.");
    await click("Give wattage a default");
    await userEvent.type(field("Default of wattage"), "60");
    expect(field("Default of wattage").type).toBe("number");
    await click("Add a declaration");
    await userEvent.type(field("Name of declaration 4"), "home");
    await userEvent.selectOptions(field("Type of home"), "obj");
    await click("Give home a default");
    await userEvent.type(field("Default of home"), `#${FIRST_ROOM}{Enter}`);
    await within(editor()).findByRole("button", { name: `#${FIRST_ROOM} The First Room` });
    await click("Move wattage up");
    await click("Move wattage up");
    expect(rows().map((r) => r[0])).toEqual(["wattage", "colour", "lit", "home"]);

    await click("Save declarations");
    await waitFor(() => expect(screen.queryByRole("form", { name: "Declarations of a lamp" })).toBeNull());
    const saved = puts(server, id);
    expect(saved).toEqual([
      {
        value: {
          wattage: { type: "int", description: "How much it draws.", default: 60 },
          colour: { type: "str", description: "Its colour.", default: "red" },
          lit: { type: "bool", description: "Whether it is lit.", default: true },
          home: { type: "obj", description: "", default: objValue(FIRST_ROOM) },
        },
      },
    ]);
    expect(Object.keys((saved[0] as { value: Record<string, Value> }).value)).toEqual([
      "wattage",
      "colour",
      "lit",
      "home",
    ]);
    // Table refreshes with the updated declarations.
    const row = within(props(article)).getByRole("row", { name: /^declarations/ });
    await waitFor(() =>
      expect(
        within(row)
          .getAllByRole("term")
          .map((t) => t.textContent),
      ).toEqual(["wattage", "colour", "lit", "home"]),
    );
  });

  it("removes a declaration, and a default, and keeps what was typed when the type changes", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { id, article } = await showLamp(server);
    await userEvent.click(within(article).getByRole("button", { name: "Edit declarations" }));
    await click("Remove lit");
    expect(rows().map((r) => r[0])).toEqual(["colour"]);
    await click("No default for colour");
    expect(rows()).toEqual([["colour", "str", "What colour it is.", null]]);
    await click("Give colour a default");
    await userEvent.type(field("Default of colour"), "5");
    await userEvent.selectOptions(field("Type of colour"), "int");
    expect([field("Default of colour").type, field("Default of colour").value]).toEqual(["number", "5"]);
    await userEvent.selectOptions(field("Type of colour"), "bool");
    expect(field("Default of colour").type).toBe("checkbox");
    await userEvent.selectOptions(field("Type of colour"), "list");
    expect(field("Default of colour").value).toBe("[]");
    await click("Save declarations");
    await waitFor(() => expect(puts(server, id)).toHaveLength(1));
    expect(puts(server, id)[0]).toEqual({
      value: { colour: { type: "list", description: "What colour it is.", default: [] } },
    });
  });

  it("says what will not do, marks it, and sends nothing", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { id, article } = await showLamp(server);
    await userEvent.click(within(article).getByRole("button", { name: "Edit declarations" }));
    await click("Add a declaration");
    await userEvent.type(field("Name of declaration 3"), "class");
    await click("Add a declaration");
    await userEvent.type(field("Name of declaration 4"), "colour");
    await click("Give colour a default"); // First colour already has a default, so this targets the duplicate row.
    await click("Save declarations");
    expect(within(editor()).getByRole("alert").textContent).toBe(
      "Not saved: Declaration 3: A property's name is a Python identifier, such as colour. It can't be a keyword or id. (And 1 more, as marked.)",
    );
    expect(field("Name of declaration 3").getAttribute("aria-invalid")).toBe("true");
    expect(field("Name of declaration 4").getAttribute("aria-invalid")).toBe("true");
    expect(within(editor()).getByText("Declaration 1 is named that.")).toBeDefined();
    expect(puts(server, id)).toEqual([]);

    // Fixing validation errors clears the alert as rows change.
    await userEvent.clear(field("Name of declaration 3"));
    await userEvent.type(field("Name of declaration 3"), "size");
    await userEvent.click(within(editor()).getAllByRole("button", { name: "Remove colour" })[0]);
    await waitFor(() => expect(within(editor()).queryByRole("alert")).toBeNull());
    await click("Save declarations");
    await waitFor(() => expect(puts(server, id)).toHaveLength(1));
  });

  it("shows the server's refusal, and keeps the editor as it was", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) =>
      method === "PUT" && url.pathname.endsWith("/props/declarations")
        ? [400, { error: "'colour' is declared with a type, one of str, text, int, float, bool, list, dict, obj" }]
        : handle(method, url, body),
    );
    const { article } = await showLamp(server);
    await userEvent.click(within(article).getByRole("button", { name: "Edit declarations" }));
    await userEvent.clear(field("Description of lit"));
    await userEvent.type(field("Description of lit"), "On or off.");
    await click("Save declarations");
    expect((await within(editor()).findByRole("alert")).textContent).toBe(
      "Not saved: 'colour' is declared with a type, one of str, text, int, float, bool, list, dict, obj",
    );
    expect(field("Description of lit").value).toBe("On or off.");
    expect(within(editor()).getByRole("button", { name: "Save declarations" })).toHaveProperty("disabled", false);
  });

  it("shows a refusal in the server's own words, as the mock checks", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { article } = await showLamp(server, { colour: { type: "colour", description: "?" } });
    await userEvent.click(within(article).getByRole("button", { name: "Edit declarations" }));
    expect(rows()).toEqual([["colour", "", "?", null]]); // Unrecognized type renders empty until a valid one is selected.
    await click("Save declarations");
    expect(within(editor()).getByRole("alert").textContent).toBe("Not saved: Declaration 1: Choose its type.");
    await userEvent.selectOptions(field("Type of colour"), "str");
    await click("Save declarations");
    await waitFor(() => expect(screen.queryByRole("form", { name: "Declarations of a lamp" })).toBeNull());
  });

  it("is left with Cancel, or Esc, as it was", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { id, article } = await showLamp(server);
    await userEvent.click(within(article).getByRole("button", { name: "Edit declarations" }));
    await click("Remove colour");
    await click("Cancel");
    expect(screen.queryByRole("form", { name: "Declarations of a lamp" })).toBeNull();
    await userEvent.click(within(article).getByRole("button", { name: "Edit declarations" }));
    expect(rows().map((r) => r[0])).toEqual(["colour", "lit"]);
    await userEvent.type(field("Description of lit"), "{Escape}");
    expect(screen.queryByRole("form", { name: "Declarations of a lamp" })).toBeNull();
    expect(puts(server, id)).toEqual([]);
  });
});

describe("Declare, on a property's row", () => {
  it("opens the declarations editor with a row for it, of its kind, and saving declares it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { id, article } = await showLamp(server);
    expect(within(article).queryByRole("form", { name: /^Settings of/ })).toBeNull(); // Lamp has no declared properties yet.
    await userEvent.click((await rowAction(article, "brightness", "Declare brightness"))!);
    expect(rows()).toEqual([
      ["colour", "str", "What colour it is.", "red"],
      ["lit", "bool", "Whether it is lit.", null],
      ["brightness", "int", "", null],
    ]);
    expect(document.activeElement).toBe(field("Description of brightness"));
    // Editor renders directly below the declarations row.
    const declarationsRow = within(props(article)).getByRole("row", { name: /^declarations/ });
    expect(editor().closest("tr")?.previousElementSibling).toBe(declarationsRow);

    await userEvent.type(field("Description of brightness"), "How bright it is.");
    // Clicking Declare on another property appends to the open editor without losing edits.
    await userEvent.click((await rowAction(article, "owners", "Declare owners"))!);
    expect(rows().map((r) => r.slice(0, 2))).toEqual([
      ["colour", "str"],
      ["lit", "bool"],
      ["brightness", "int"],
      ["owners", "list"],
    ]);
    expect(field("Description of brightness").value).toBe("How bright it is.");
    await click("Save declarations");
    await waitFor(() => expect(puts(server, id)).toHaveLength(1));
    expect(puts(server, id)[0]).toEqual({
      value: {
        ...LAMP_DECLARATIONS,
        brightness: { type: "int", description: "How bright it is." },
        owners: { type: "list", description: "" },
      },
    });
    // Newly declared properties now appear in the Settings form in declaration order.
    const settings = await within(article).findByRole("form", { name: "Settings of a lamp" });
    expect(within(settings).getByLabelText("brightness")).toHaveProperty("value", "3");
    expect(within(settings).getByText("How bright it is.")).toBeDefined();
    expect(within(props(article)).queryByRole("button", { name: "More for brightness" })).toBeNull();
  });

  it("focuses the row of a property declared already in the editor, rather than add another", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { article } = await showLamp(server);
    await userEvent.click((await rowAction(article, "label", "Declare label"))!);
    await userEvent.click(field("Name of declaration 1"));
    await userEvent.click((await rowAction(article, "label", "Declare label"))!);
    expect(rows().map((r) => r[0])).toEqual(["colour", "lit", "label"]);
    expect(document.activeElement).toBe(field("Description of label"));
  });

  it("adds the declarations property where the object has none", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { id, article } = await showLamp(server, null);
    await userEvent.click((await rowAction(article, "on", "Declare on"))!);
    expect(rows()).toEqual([["on", "bool", "", null]]);
    await userEvent.type(field("Description of on"), "Whether it is on.");
    await click("Save declarations");
    await waitFor(() => expect(sent(server, "POST", `/api/objects/${id}/props`)).toHaveLength(1));
    expect(sent(server, "POST", `/api/objects/${id}/props`)[0].body).toEqual({
      name: "declarations",
      value: { on: { type: "bool", description: "Whether it is on." } },
      perms: "rc",
    });
    expect(await within(article).findByRole("form", { name: "Settings of a lamp" })).toBeDefined();
  });

  it("is offered on what the viewer owns, or to a wizard, and not on declarations itself", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { article } = await showLamp(server);
    for (const name of ["brightness", "glow", "label", "story", "on", "owners", "spare"]) {
      expect(await rowAction(article, name, `Declare ${name}`)).not.toBeNull(); // Action lives under the row's overflow menu.
    }
    expect(await rowAction(article, "declarations", "Declare declarations")).toBeNull();

    // Not offered on Merlin's rock.
    await searchAndChoose("rock", `a grey rock #${ROCK}`);
    const rock = await screen.findByRole("article", { name: `a grey rock (#${ROCK})` });
    await unfoldInherited(rock);
    expect(within(rock).queryAllByRole("button", { name: /^(Declare|More for) / })).toEqual([]);
  });

  it("is not offered on a property the viewer may not change", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const handle = server.handle.bind(server);
    // Simulate a readable but non-writable property on a player's object.
    vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
      const [status, info] = handle(method, url, body);
      if (method !== "GET" || !/^\/api\/objects\/\d+$/.test(url.pathname) || status !== 200) return [status, info];
      const view = info as { props: { name: string; writable: boolean }[] };
      return [status, { ...view, props: view.props.map((p) => (p.name === "glow" ? { ...p, writable: false } : p)) }];
    });
    const { article } = await showLamp(server);
    expect(await rowAction(article, "brightness", "Declare brightness")).not.toBeNull();
    expect(await rowAction(article, "glow", "Declare glow")).toBeNull();
  });

  it("is offered to a wizard on anything", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
    const rock = await screen.findByRole("article", { name: `a grey rock (#${ROCK})` });
    expect(await rowAction(rock, "note", "Declare note")).not.toBeNull();
  });
});

describe("declaredTypeOf", () => {
  it("is the type a property's value is", () => {
    const values: [Value, string][] = [
      ["Lamp", "str"],
      ["two\nlines", "text"],
      [3, "int"],
      [0.5, "float"],
      [true, "bool"],
      [[1], "list"],
      [{ a: 1 }, "dict"],
      [objValue(1), "obj"],
      [null, "obj"],
    ];
    expect(values.map(([value]) => declaredTypeOf(value))).toEqual(values.map(([, type]) => type));
  });
});

describe("declarationsOf", () => {
  it("is the declarations the rows were made from", () => {
    const declarations = {
      a: { type: "str", description: "A.", default: "x" },
      b: { type: "obj", description: "", default: null },
      c: { type: "dict", description: "C.", default: { k: [1] } },
      d: { type: "float", description: "D.", default: 1.5 },
    };
    expect(declarationsOf(declarationRows(declarations))).toEqual({ value: declarations });
  });
});
