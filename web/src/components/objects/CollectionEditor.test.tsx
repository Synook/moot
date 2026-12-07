import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALICE, FIRST_ROOM, ROCK } from "../../mock/server";
import { objValue, type Me, type Value } from "../../moot";
import { mockServer, sent } from "../../test/helpers";
import { valueOfRows, rowsOf } from "./CollectionEditor";
import { ObjectBrowser, type TextRequest } from "./ObjectBrowser";
import { ValueEditor } from "./ValueEditor";

/** Renders ValueEditor for `name` with `value` and returns callbacks and the form element. */
function edit(value: Value, name = "things") {
  mockServer({ loggedIn: "alice" }); // Backing server for object picker search and chip labels.
  const onSave = vi.fn(async (_value: Value) => {});
  const onCancel = vi.fn();
  render(<ValueEditor name={name} value={value} onSave={onSave} onCancel={onCancel} />);
  return { onSave, onCancel, form: screen.getByRole("form", { name: `Change ${name}` }) };
}

const field = (label: string) => screen.getByLabelText(label) as HTMLInputElement;
const click = (name: string) => userEvent.click(screen.getByRole("button", { name }));
const save = () => click("Save");
/** Extracts `[kind, (key?), displayedValue]` tuples from each row in the form. */
const rows = (form: HTMLElement) =>
  within(form)
    .getAllByRole("listitem")
    .map((li) => {
      const control = li.querySelector<HTMLInputElement>("[id$=-value]")!;
      const key = li.querySelector<HTMLInputElement>("[id$=-key]");
      const shown = control.type === "checkbox" ? String(control.checked) : control.value;
      return [li.dataset.kind, ...(key ? [key.value] : []), shown];
    });

describe("The list editor", () => {
  it("has a row for each item, with the control for its kind, and null or a list or a dict in it as JSON", async () => {
    const { form } = edit(["Bob", 3, true, objValue(ROCK), null, [1, 2]]);
    expect(rows(form)).toEqual([
      ["string", "Bob"],
      ["number", "3"],
      ["boolean", "true"],
      ["obj", ""], // Picker search input is empty; the selected object renders as a chip.
      ["json", "null"],
      ["json", "[1,2]"],
    ]);
    expect(field("Item 1 of things").tagName).toBe("TEXTAREA");
    expect(field("Item 2 of things").type).toBe("number");
    expect(field("Item 3 of things").type).toBe("checkbox");
    expect(field("Item 4 of things").type).toBe("search");
    expect(await within(form).findByTitle(`a grey rock (#${ROCK})`)).toBeDefined();
    // Each row links to its kind badge via aria-describedby.
    expect(field("Item 5 of things").getAttribute("aria-describedby")).toBeTruthy();
    expect(document.getElementById(field("Item 5 of things").getAttribute("aria-describedby")!)?.textContent).toBe(
      "JSON",
    );
    expect(document.activeElement).toBe(field("Item 1 of things"));
  });

  it("adds an item of the kind chosen, and saves the whole list", async () => {
    const { form, onSave } = edit(["Bob"]);
    const kind = screen.getByRole("combobox", { name: "Kind of the new item" });
    expect((kind as HTMLSelectElement).value).toBe("string"); // Defaults to the last item's kind.
    expect(
      within(kind)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["text", "number", "true/false", "object", "JSON"]);

    await click("Add item");
    expect(document.activeElement).toBe(field("Item 2 of things"));
    await userEvent.type(field("Item 2 of things"), "Carol");
    await userEvent.selectOptions(kind, "number");
    await click("Add item");
    await userEvent.type(field("Item 3 of things"), "7");
    await userEvent.selectOptions(kind, "true/false");
    await click("Add item");
    await userEvent.click(field("Item 4 of things"));
    await userEvent.selectOptions(kind, "object");
    await click("Add item");
    expect(document.activeElement).toBe(field("Item 5 of things"));
    await userEvent.type(field("Item 5 of things"), `#${FIRST_ROOM}{Enter}`);
    expect(await within(form).findByTitle(`The First Room (#${FIRST_ROOM})`)).toBeDefined();
    await userEvent.selectOptions(kind, "JSON");
    await click("Add item");
    await userEvent.click(field("Item 6 of things"));
    await userEvent.paste('{"a": [1]}');

    await save();
    expect(onSave).toHaveBeenCalledWith(["Bob", "Carol", 7, true, objValue(FIRST_ROOM), { a: [1] }]);
  });

  it("removes an item, and moves one up or down", async () => {
    const { form, onSave } = edit(["a", "b", "c", "d"]);
    const order = () => rows(form).map((r) => r[1]);
    expect(screen.getByRole("button", { name: "Move item 1 up" })).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: "Move item 4 down" })).toHaveProperty("disabled", true);

    await click("Move item 3 up");
    expect(order()).toEqual(["a", "c", "b", "d"]);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Move item 2 up" })); // Follows moved item.
    await click("Move item 2 up");
    expect(order()).toEqual(["c", "a", "b", "d"]);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Move item 1 down" })); // Up is disabled at top.
    await click("Move item 1 down");
    await click("Move item 2 down");
    expect(order()).toEqual(["a", "b", "c", "d"]);

    await click("Remove item 2");
    expect(order()).toEqual(["a", "c", "d"]);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Remove item 2" })); // Moves to next row's remove button.
    await click("Move item 3 up");
    await save();
    expect(onSave).toHaveBeenCalledWith(["a", "d", "c"]);
  });

  it("empties a list, and starts one from nothing", async () => {
    const { form, onSave } = edit(["only"]);
    await click("Remove item 1");
    expect(within(form).getByText("No items.")).toBeDefined();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Add item" }));
    await save();
    expect(onSave).toHaveBeenCalledWith([]);
  });

  it("says which items will not do, marks them, and saves nothing", async () => {
    const { onSave } = edit(["a", 1, objValue(ROCK)]);
    await userEvent.clear(field("Item 2 of things"));
    await userEvent.click(screen.getByRole("button", { name: "Clear item 3 of things" }));
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Kind of the new item" }), "JSON");
    await click("Add item");
    await userEvent.click(field("Item 4 of things"));
    await userEvent.paste("[1,");
    // JSON rows validate as the user types.
    expect(field("Item 4 of things").getAttribute("aria-invalid")).toBe("true");
    await save();
    expect(screen.getByRole("alert").textContent).toBe(
      "Item 2: That is not a number, such as 2.5. (And 2 more, as marked.)",
    );
    expect(
      ["Item 1", "Item 2", "Item 3", "Item 4"].map((n) => field(`${n} of things`).getAttribute("aria-invalid")),
    ).toEqual([null, "true", "true", "true"]);
    expect(screen.getByText("No object is chosen. Choose one or remove it.")).toBeDefined();
    expect(onSave).not.toHaveBeenCalled();

    // Fixing invalid rows updates and clears the alert incrementally.
    await userEvent.type(field("Item 2 of things"), "2");
    await click("Remove item 3");
    expect(screen.getByRole("alert").textContent).toMatch(/^Item 3: That is not JSON/);
    await userEvent.click(field("Item 3 of things"));
    await userEvent.paste("2]");
    expect(screen.queryByRole("alert")).toBeNull();
    await save();
    expect(onSave).toHaveBeenCalledWith(["a", 2, [1, 2]]);
  });

  it("edits the list as JSON, from what the rows hold", async () => {
    const { onSave } = edit(["a", 1]);
    await click("Remove item 2");
    await click("as JSON");
    const json = field("Value of things");
    expect(json.value).toBe('["a"]');
    await userEvent.clear(json);
    await userEvent.paste('{"now": "a dict"}');
    await save();
    expect(onSave).toHaveBeenCalledWith({ now: "a dict" });
  });

  it("makes null a list, a row at a time", async () => {
    const { onSave } = edit(null, "pending");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Set pending to" }), "list");
    expect(screen.getByText("No items.")).toBeDefined();
    await click("Add item");
    await userEvent.type(field("Item 1 of pending"), "first{Enter}");
    expect(onSave).toHaveBeenCalledWith(["first"]);
  });

  it("leaves the value as it was with Esc", async () => {
    const { onCancel } = edit(["a"]);
    await userEvent.type(field("Item 1 of things"), "b{Escape}");
    expect(onCancel).toHaveBeenCalled();
  });
});

describe("The dict editor", () => {
  it("has a row for each entry, with its key and the control for its value's kind", async () => {
    const { form } = edit({ chess: 3, motto: "Carpe diem.", home: objValue(FIRST_ROOM), awake: false, go: [1] });
    expect(rows(form)).toEqual([
      ["number", "chess", "3"],
      ["string", "motto", "Carpe diem."],
      ["obj", "home", ""],
      ["boolean", "awake", "false"],
      ["json", "go", "[1]"],
    ]);
    expect(document.activeElement).toBe(field("Key 1 of things"));
    expect(await within(form).findByTitle(`The First Room (#${FIRST_ROOM})`)).toBeDefined();
  });

  it("adds, removes and moves entries, and saves them in their order", async () => {
    const { onSave } = edit({ chess: 3, go: 1 });
    await click("Add entry");
    expect(document.activeElement).toBe(field("Key 3 of things")); // Focuses key input first.
    await userEvent.type(field("Key 3 of things"), "draughts");
    await userEvent.type(field("Value 3 of things"), "2");
    await click("Move entry 3 up");
    await click("Remove entry 1");
    await userEvent.clear(field("Key 2 of things"));
    await userEvent.type(field("Key 2 of things"), "weiqi");
    await save();
    expect(onSave).toHaveBeenCalledTimes(1);
    const saved = onSave.mock.calls[0][0] as Record<string, Value>;
    expect(saved).toEqual({ draughts: 2, weiqi: 1 });
    expect(Object.keys(saved)).toEqual(["draughts", "weiqi"]);
  });

  it("says when an entry has no key, or the key of another, and saves nothing", async () => {
    const { onSave } = edit({ chess: 3 });
    await click("Add entry");
    await userEvent.type(field("Value 2 of things"), "4");
    await save();
    expect(screen.getByRole("alert").textContent).toBe("Entry 2: It has no key.");
    expect(field("Key 2 of things").getAttribute("aria-invalid")).toBe("true");
    expect(field("Value 2 of things").getAttribute("aria-invalid")).toBeNull();
    await userEvent.type(field("Key 2 of things"), "chess");
    expect(screen.getByRole("alert").textContent).toBe("Entry 2: Entry 1 has that key already.");
    await userEvent.type(field("Key 2 of things"), "960");
    expect(screen.queryByRole("alert")).toBeNull();
    await save();
    expect(onSave).toHaveBeenCalledWith({ chess: 3, chess960: 4 });
  });
});

describe("valueOfRows", () => {
  it("is the value the rows were made from", () => {
    const list: Value[] = ["a", 1, false, objValue(3), null, [1, { b: 2 }], { c: [] }];
    expect(valueOfRows("list", rowsOf(list))).toEqual({ value: list });
    const dict = { a: 1, b: objValue(2), c: { d: null } };
    expect(valueOfRows("dict", rowsOf(dict))).toEqual({ value: dict });
  });
});

describe("The list and dict editors, in the object browser", () => {
  const alice: Me = { login: "alice", player: ALICE, name: "Alice" };

  async function showAlice(onOpenText?: (request: TextRequest) => void) {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ALICE).props.friends = { value: ["Bob", "Carol"], owner: ALICE, perms: "rw", defines: true };
    server.obj(ALICE).props.treasures = { value: [objValue(ROCK)], owner: ALICE, perms: "rw", defines: true };
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} onOpenText={onOpenText} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    const article = await screen.findByRole("article", { name: `Alice (#${ALICE})` });
    return { server, article, table: within(article).getByRole("table") };
  }

  it("edits a list in a row of its own, as wide as the table, and saves it with PUT", async () => {
    const { server, table } = await showAlice();
    await click("Edit treasures");
    const form = screen.getByRole("form", { name: "Change treasures" });
    const cell = form.closest("td")!;
    expect(cell.colSpan).toBe(3);
    expect(cell.closest("tr")!.previousElementSibling!.querySelector("th code")?.textContent).toBe("treasures");
    // The current value stays visible above the editor without action buttons.
    expect(within(table).queryByRole("button", { name: "Edit treasures" })).toBeNull();

    await userEvent.selectOptions(within(form).getByRole("combobox", { name: "Kind of the new item" }), "object");
    await userEvent.click(within(form).getByRole("button", { name: "Add item" }));
    await userEvent.type(field("Item 2 of treasures"), `#${FIRST_ROOM}{Enter}`);
    await within(form).findByRole("button", { name: `#${FIRST_ROOM} The First Room` });
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("form", { name: "Change treasures" })).toBeNull());
    expect(sent(server, "PUT", `/api/objects/${ALICE}/props/treasures`).map((r) => r.body)).toEqual([
      { value: [objValue(ROCK), objValue(FIRST_ROOM)] },
    ]);
    const row = within(table).getByRole("row", { name: /^treasures/ });
    await waitFor(() =>
      expect(
        within(row)
          .getAllByRole("listitem")
          .map((li) => li.textContent),
      ).toEqual([`#${ROCK} a grey rock`, `#${FIRST_ROOM} The First Room`]),
    );
  });

  it("keeps the editor pane, as JSON, for a list", async () => {
    const onOpenText = vi.fn();
    await showAlice(onOpenText);
    await click("Open friends in the editor");
    expect(onOpenText).toHaveBeenCalledWith({ object: ALICE, prop: "friends", json: true });
  });
});
