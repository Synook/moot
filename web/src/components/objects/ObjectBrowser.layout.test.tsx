// Tests for ObjectView layout: collapsible inherited properties, section jump links,
// row overflow menus (Declare/Override), and icon button accessibility.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ALICE, FIRST_ROOM, MERLIN, PET, PLAYER, ROCK, ROOT, THING } from "../../mock/server";
import type { Me } from "../../moot";
import { make, mockServer, rowAction, searchAndChoose, unfoldInherited } from "../../test/helpers";
import { ObjectBrowser, propertiesLabel, SECTION_NAMES } from "./ObjectBrowser";

const alice: Me = { login: "alice", player: ALICE, name: "Alice" };
const programmer: Me = { ...alice, grants: ["programmer"] };
const merlin: Me = { login: "merlin", player: MERLIN, name: "Merlin" };

const view = (name: string) => screen.findByRole("article", { name });

/** Returns the inherited-properties fold toggle inside `article`. */
const foldOf = (article: HTMLElement) => within(article).getByRole("button", { name: /^Inherited / });

/** Returns visible property names in table order inside `article`. */
const shownProps = (article: HTMLElement) =>
  [...article.querySelectorAll("table th[scope='row'] code")].map((code) => code.textContent);

afterEach(() => {
  vi.restoreAllMocks();
});

describe("the inherited properties, folded", () => {
  it("folds what an object inherits under a row that counts them, its own open above", async () => {
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
    const rock = await view(`a grey rock (#${ROCK})`);
    expect(shownProps(rock)).toEqual(["note"]); // Own property only.
    const fold = foldOf(rock);
    expect(fold.textContent).toBe("Inherited 3 properties");
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    expect(fold.hasAttribute("aria-controls")).toBe(false); // Omitted while collapsed.
    expect(fold.querySelector("svg")?.dataset.icon).toBe("chevron");
    expect(fold.closest("tr")?.querySelector("td")?.colSpan).toBe(3); // Spans all three table columns.

    await userEvent.click(fold);
    expect(fold.getAttribute("aria-expanded")).toBe("true");
    const rows = document.getElementById(fold.getAttribute("aria-controls")!)!;
    expect(rows.tagName).toBe("TBODY");
    expect(shownProps(rock)).toEqual(["note", "weight", "description", "aliases"]);
    const inherited = [...rows.querySelectorAll("th code")].map((c) => c.textContent);
    expect(inherited).toEqual(["weight", "description", "aliases"]);

    await userEvent.click(fold);
    expect(shownProps(rock)).toEqual(["note"]);
  });

  it("says one as one, and has no fold where nothing is inherited", async () => {
    expect([propertiesLabel(1), propertiesLabel(2)]).toEqual(["1 property", "2 properties"]);
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await searchAndChoose(`#${ROOT}{Enter}`, `Root Class #${ROOT}`);
    const root = await view(`Root Class (#${ROOT})`);
    // Root defines all its properties itself, so no fold toggle renders.
    expect(within(root).queryByRole("button", { name: /^Inherited / })).toBeNull();
    expect(shownProps(root)).toEqual(["description", "aliases"]);
  });

  it("keeps each object's fold as the player left it, for as long as the pane is", async () => {
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    expect(foldOf(room).getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(within(room).getByRole("button", { name: `#${ROCK} a grey rock` }));
    let rock = await view(`a grey rock (#${ROCK})`);
    await userEvent.click(foldOf(rock));
    expect(foldOf(rock).getAttribute("aria-expanded")).toBe("true");

    // Other objects start collapsed while previously expanded objects retain their state.
    await userEvent.click(within(rock).getByRole("button", { name: "Back" }));
    const again = await view(`The First Room (#${FIRST_ROOM})`);
    expect(foldOf(again).getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(within(again).getByRole("button", { name: `#${ROCK} a grey rock` }));
    rock = await view(`a grey rock (#${ROCK})`);
    expect(foldOf(rock).getAttribute("aria-expanded")).toBe("true");
    expect(shownProps(rock)).toContain("weight");
    // Fold state survives object refresh.
    await userEvent.click(within(rock).getByRole("button", { name: "Refresh a grey rock" }));
    await waitFor(() => expect(foldOf(rock).getAttribute("aria-expanded")).toBe("true"));
  });

  it("puts the declarations editor under the table while the declarations row is folded away", async () => {
    const server = mockServer({ loggedIn: "alice" });
    // Parent lamp defines empty declarations; child lamp defines its own `wick` property.
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    server.obj(lamp.id).props.declarations = { value: {}, owner: ALICE, perms: "rc", defines: true };
    const small = make(server, { parent: lamp.id, name: "a small lamp", where: "inventory" });
    server.obj(small.id).props.wick = { value: 12, owner: ALICE, perms: "rc", defines: true };
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await searchAndChoose(`#${small.id}{Enter}`, `a small lamp #${small.id}`);
    const article = await view(`a small lamp (#${small.id})`);
    // Declarations is inherited and collapsed, so DeclarationsEditor anchors below the table.
    expect(shownProps(article)).toEqual(["wick"]);
    await userEvent.click((await rowAction(article, "wick", "Declare wick"))!);
    const editor = within(article).getByRole("form", { name: "Declarations of a small lamp" });
    expect(editor.closest("table")).toBeNull();
    // Expanding inherited properties moves the editor directly below the declarations row.
    await userEvent.click(foldOf(article));
    const moved = within(article).getByRole("form", { name: "Declarations of a small lamp" });
    expect(moved.closest("tr")?.previousElementSibling?.querySelector("th code")?.textContent).toBe("declarations");
  });
});

describe("the links to the sections", () => {
  /** Returns the labels of section jump buttons in `article`. */
  const links = (article: HTMLElement) =>
    within(within(article).getByRole("navigation", { name: "Sections" }))
      .getAllByRole("button")
      .map((b) => b.textContent);

  it("links to each section the object has, and only those, in their order, in the header", async () => {
    const server = mockServer({ loggedIn: "alice", roomEvents: true });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    // Rooms have Exits, Properties, and Verbs (no Settings without declarations).
    expect(links(room)).toEqual(["Exits", "Properties", "Verbs"]);
    expect(room.querySelector("header")?.contains(within(room).getByRole("navigation", { name: "Sections" }))).toBe(
      true,
    );
    // Section jump links match rendered `[data-section]` elements in order.
    const sections = [...room.querySelectorAll<HTMLElement>("[data-section]")];
    expect(sections.map((s) => SECTION_NAMES[s.dataset.section as keyof typeof SECTION_NAMES])).toEqual(links(room));

    // Pets lead with Settings; players have Features instead of Exits.
    const pet = make(server, { parent: PET, name: "Tibbles", where: "here" });
    await searchAndChoose("Tibbles", `Tibbles #${pet.id}`);
    expect(links(await view(`Tibbles (#${pet.id})`))).toEqual(["Settings", "Properties", "Verbs"]);
    await searchAndChoose("Alice", `Alice #${ALICE}`);
    expect(links(await view(`Alice (#${ALICE})`))).toEqual(["Features", "Properties", "Verbs"]);
  });

  it("scrolls the view to the section, its heading just under the header, which then has the focus", async () => {
    mockServer({ loggedIn: "alice", roomEvents: true });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    const scroller = room.parentElement!; // Scrollable pane body.
    const header = room.querySelector("header")!;
    const verbs = room.querySelector<HTMLElement>('[data-section="verbs"]')!;
    // Mock browser geometry (jsdom returns zeroes): pane at top=100 scrolled 50px with 12px padding,
    // sticky 80px header at top=-12px, and Verbs section at top=900.
    const rect = (top: number, height = 0) => ({ top, height, bottom: top + height }) as DOMRect;
    vi.spyOn(scroller, "getBoundingClientRect").mockReturnValue(rect(100, 600));
    vi.spyOn(header, "getBoundingClientRect").mockReturnValue(rect(88, 80));
    vi.spyOn(verbs, "getBoundingClientRect").mockReturnValue(rect(900, 400));
    scroller.scrollTop = 50;
    const styled = window.getComputedStyle.bind(window);
    vi.spyOn(window, "getComputedStyle").mockImplementation((el: Element) => {
      if (el === header) return { position: "sticky", top: "-12px" } as CSSStyleDeclaration;
      if (el === scroller) return { paddingTop: "12px" } as CSSStyleDeclaration;
      return styled(el);
    });
    const scrollTo = vi.fn();
    scroller.scrollTo = scrollTo as typeof scroller.scrollTo;

    await userEvent.click(within(room).getByRole("button", { name: "Verbs" }));
    // Offset: (900 - 100 + 50) minus 80px sticky header and 8px gap.
    expect(scrollTo).toHaveBeenCalledWith({ top: 900 - 100 + 50 - 80 - 8, behavior: "smooth" });
    const heading = within(verbs).getByRole("heading", { level: 3 });
    expect(document.activeElement).toBe(heading);
    expect(heading.tabIndex).toBe(-1); // Programmatically focusable without entering tab order.

    // Non-sticky headers (for example, while a mobile keyboard is open) do not subtract height.
    vi.mocked(window.getComputedStyle).mockImplementation((el: Element) =>
      el === header ? ({ position: "static", top: "-12px" } as CSSStyleDeclaration) : styled(el),
    );
    await userEvent.click(within(room).getByRole("button", { name: "Exits" }));
    const exits = room.querySelector<HTMLElement>('[data-section="exits"]')!;
    const top = exits.getBoundingClientRect().top; // jsdom default (0).
    expect(scrollTo).toHaveBeenLastCalledWith({ top: Math.max(0, top - 100 + 50 - 8), behavior: "smooth" });
    expect(document.activeElement).toBe(within(exits).getByRole("heading", { level: 3 }));
  });
});

describe("a row's rarer actions, behind its …", () => {
  it("has Declare and Override in each row's menu, not on the row, each item a row as wide as the menu", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ALICE).props.motto = { value: "Carpe diem.", owner: ALICE, perms: "rw", defines: true };
    render(<ObjectBrowser me={programmer} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    const article = await view(`Alice (#${ALICE})`);
    expect(within(article).queryAllByRole("button", { name: /^(Declare|Override) / })).toEqual([]);

    const more = within(article).getByRole("button", { name: "More for motto" });
    expect([more.getAttribute("aria-expanded"), more.title]).toEqual(["false", "More for motto: Declare"]);
    const declare = (await rowAction(article, "motto", "Declare motto"))!;
    expect(more.getAttribute("aria-expanded")).toBe("true");
    expect([declare.className, declare.textContent]).toEqual(["menu-item", "Declare"]);
    expect(declare.closest(".menu")?.id).toBe(more.getAttribute("aria-controls"));
    await userEvent.keyboard("{Escape}");
    expect(within(article).queryByRole("group", { name: "More for motto" })).toBeNull();
    expect(document.activeElement).toBe(more);

    const verbs = within(article).getByRole("region", { name: "Verbs" });
    const override = (await rowAction(verbs, `#${PLAYER}.inventory on Alice`, `Override #${PLAYER}.inventory`))!;
    expect([override.className, override.textContent]).toEqual(["menu-item", "Override"]);
    // Overflow button sits at the end of the verb row.
    const line = within(verbs).getByRole("button", { name: `More for #${PLAYER}.inventory on Alice` }).closest("div")!;
    expect(line.firstElementChild?.textContent).toBe("inventory"); // Accessible name is #5.inventory.
  });
});

describe("the controls that are an icon alone", () => {
  /** Collects accessibility metadata for every `.icon-button` inside `container`. */
  function iconButtons(container: HTMLElement) {
    return [...container.querySelectorAll<HTMLButtonElement>(".icon-button")].map((button) => {
      const name = button.getAttribute("aria-label") ?? "";
      const svg = button.querySelector("svg");
      return {
        name,
        // Accessible name resolves the button via Testing Library queries.
        found: name !== "" && within(container).getAllByRole("button", { name }).includes(button),
        title: button.title,
        text: button.textContent,
        icon: svg?.dataset.icon,
        hidden: svg?.getAttribute("aria-hidden"),
      };
    });
  }

  /** Asserts every icon button has an accessible name, tooltip, empty text content, and aria-hidden SVG. */
  function expectNamed(container: HTMLElement) {
    const found = iconButtons(container);
    expect(found.length).toBeGreaterThan(0);
    for (const b of found) {
      expect(b.name.trim(), JSON.stringify(b)).not.toBe("");
      expect(b.found, b.name).toBe(true);
      expect(b.title.trim(), b.name).not.toBe("");
      expect([b.text, b.hidden], b.name).toEqual(["", "true"]);
      expect(b.icon, b.name).toBeDefined();
    }
    return found;
  }

  it("names every one in a room's view, a wizard's, with its exits, properties, menus and verbs", async () => {
    mockServer({ loggedIn: "merlin", roomEvents: true });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} onOpenText={vi.fn()} />);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    await within(room).findByRole("button", { name: /^Remove #\d+ a garden gate from the exits$/ });
    await unfoldInherited(room);
    const icons = expectNamed(room).map((b) => b.icon);
    // Header icons (back, refresh, more), exit remove buttons, and row actions (edit, open, more).
    for (const icon of ["back", "refresh", "more", "close", "edit", "open"]) expect(icons).toContain(icon);
  });

  it("names every one in a player's own view and a pet's settings, the editor's arrow among them", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ALICE).props.story = { value: "Once.\nTwice.", owner: ALICE, perms: "rw", defines: true };
    const pet = make(server, { parent: PET, name: "Tibbles", where: "here" });
    server.obj(ALICE).props.features = { value: [{ __obj__: ROCK }], owner: ALICE, perms: "rc", defines: false };
    render(<ObjectBrowser me={programmer} onOpenVerb={vi.fn()} onOpenText={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    const me = await view(`Alice (#${ALICE})`);
    await within(me).findByRole("button", { name: `Remove #${ROCK} a grey rock from the features` });
    await unfoldInherited(me);
    const mine = expectNamed(me).map((b) => b.name);
    expect(mine).toContain(`Remove #${ROCK} a grey rock from the features`);
    expect(mine).toEqual(expect.arrayContaining(["Edit story", "Edit story here", "More for story"]));

    await searchAndChoose("Tibbles", `Tibbles #${pet.id}`);
    const settings = within(await view(`Tibbles (#${pet.id})`)).getByRole("form", { name: "Settings of Tibbles" });
    expect(expectNamed(settings).map((b) => b.name)).toContain("Open sound in the editor");
  });
});
