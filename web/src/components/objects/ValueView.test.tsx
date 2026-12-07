import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALICE, FIRST_ROOM, ROCK } from "../../mock/server";
import { objValue, type Me, type Value } from "../../moot";
import { mockServer } from "../../test/helpers";
import { ObjectBrowser } from "./ObjectBrowser";
import { OpenObject } from "./ObjChip";
import { SHOWN_ITEMS, ValueView } from "./ValueView";

/** Renders `ValueView` for `value` inside an `OpenObject` provider backed by a mock server. */
function show(value: Value, open = vi.fn()) {
  mockServer({ loggedIn: "alice" }); // Resolves object names for ObjChip.
  const { container } = render(
    <OpenObject.Provider value={open}>
      <ValueView value={value} />
    </OpenObject.Provider>,
  );
  return container;
}

const items = (container: HTMLElement) => within(container).queryAllByRole("listitem");
const texts = (elements: HTMLElement[]) => elements.map((e) => e.textContent);

describe("ValueView, of a list", () => {
  it("shows an object in it as a chip, by its name, which opens that object", async () => {
    const open = vi.fn();
    const shown = show([objValue(ROCK), objValue(FIRST_ROOM)], open);
    await waitFor(() => expect(texts(items(shown))).toEqual([`#${ROCK} a grey rock`, `#${FIRST_ROOM} The First Room`]));
    expect(shown.textContent).not.toContain("__obj__");
    await userEvent.click(screen.getByRole("button", { name: `#${ROCK} a grey rock` }));
    expect(open).toHaveBeenCalledWith(ROCK);
  });

  it("shows each item as a value alone is shown, and a list or a dict in it as JSON", () => {
    const shown = show(["Bob", "", 3, 2.5, true, null, [1, 2], { a: 1 }, "two\nlines"]);
    expect(texts(items(shown))).toEqual(["Bob", "empty", "3", "2.5", "true", "null", "[1,2]", '{"a":1}', "two2 lines"]);
    expect(items(shown).map((li) => li.dataset.kind)).toEqual([
      "string",
      "string",
      "number",
      "number",
      "boolean",
      "null",
      "list",
      "dict",
      "string",
    ]);
    expect(within(items(shown)[6]).getByText("[1,2]").tagName).toBe("CODE");
    expect(shown.textContent).not.toContain('"Bob"'); // Strings render unquoted.
  });

  it(`shows the first ${SHOWN_ITEMS} items of a long list, and how many more, which shows them`, async () => {
    const letters = "abcdefghijklmno".split("");
    const shown = show(letters);
    expect(texts(items(shown))).toEqual(letters.slice(0, SHOWN_ITEMS));
    await userEvent.click(screen.getByRole("button", { name: "and 5 more" }));
    expect(texts(items(shown))).toEqual(letters);
    expect(screen.queryByRole("button", { name: /more$/ })).toBeNull();
  });

  it(`shows a list of ${SHOWN_ITEMS} whole`, () => {
    const shown = show(Array.from({ length: SHOWN_ITEMS }, (_, i) => i));
    expect(items(shown)).toHaveLength(SHOWN_ITEMS);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("shows an empty list as a marker", () => {
    const shown = show([]);
    expect(shown.textContent).toBe("[]");
    expect(items(shown)).toEqual([]);
  });
});

describe("ValueView, of a dict", () => {
  it("shows each entry as key: value, an object as a chip", async () => {
    const shown = show({ chess: 3, motto: "Carpe diem.", home: objValue(FIRST_ROOM), go: [1, 2], none: null });
    const terms = within(shown).getAllByRole("term");
    const definitions = within(shown).getAllByRole("definition");
    expect(texts(terms)).toEqual(["chess", "motto", "home", "go", "none"]);
    await waitFor(() =>
      expect(texts(definitions)).toEqual(["3", "Carpe diem.", `#${FIRST_ROOM} The First Room`, "[1,2]", "null"]),
    );
    expect(within(definitions[2]).getByRole("button").title).toBe(`The First Room (#${FIRST_ROOM})`);
  });

  it(`shows the first ${SHOWN_ITEMS} entries of a dict of many, and how many more`, async () => {
    const dict = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`k${i}`, i]));
    const shown = show(dict);
    expect(within(shown).getAllByRole("term")).toHaveLength(SHOWN_ITEMS);
    await userEvent.click(screen.getByRole("button", { name: "and 2 more" }));
    expect(texts(within(shown).getAllByRole("term"))).toEqual(Object.keys(dict));
  });

  it("shows an empty dict as a marker", () => {
    expect(show({}).textContent).toBe("{}");
  });
});

describe("ValueView, in the object browser", () => {
  const alice: Me = { login: "alice", player: ALICE, name: "Alice" };

  it("shows a property holding objects, such as contents, as a row of chips", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ALICE).props.contents = {
      value: [objValue(ROCK), objValue(FIRST_ROOM)],
      owner: ALICE,
      perms: "r",
      defines: true,
    };
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    const article = await screen.findByRole("article", { name: `Alice (#${ALICE})` });
    const row = within(within(article).getByRole("table")).getByRole("row", { name: /^contents/ });
    const list = within(row).getByRole("list");
    await waitFor(() =>
      expect(
        within(list)
          .getAllByRole("button")
          .map((b) => b.textContent),
      ).toEqual([`#${ROCK} a grey rock`, `#${FIRST_ROOM} The First Room`]),
    );
    expect(row.textContent).not.toContain("__obj__");
    await userEvent.click(within(list).getByRole("button", { name: `#${ROCK} a grey rock` }));
    await screen.findByRole("article", { name: `a grey rock (#${ROCK})` });
  });
});
