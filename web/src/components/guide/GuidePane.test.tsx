// Tests for GuidePane: section/page navigation, breadcrumbs, TOC, pager, deep links, remembered pages, search,
// reference filtering, and opening in a new tab.

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { guidePage, MOCK_BUILTINS, MOCK_GUIDE_SECTIONS, notFound, type MockServer } from "../../mock/server";
import { GUIDE_TAB } from "../../moot";
import { clickPrevented, mockServer, sent } from "../../test/helpers";
import { GUIDE_KEY, GuidePane } from "./GuidePane";

/** Overrides the mock server to return a custom guide page for every `/guide/*` route except `index.json`. */
function serveGuide(server: MockServer, body: string, above = ""): void {
  const handle = server.handle.bind(server);
  vi.spyOn(server, "handle").mockImplementation((method, url, b) =>
    url.pathname.startsWith("/guide/") && url.pathname !== "/guide/index.json"
      ? [200, guidePage("A guide", body, above)]
      : handle(method, url, b),
  );
}

const pane = () => screen.getByTestId("pane");
const choose = () => within(pane()).getByRole("navigation", { name: "Guides" });
const sectionList = () => within(choose()).getByRole("combobox", { name: "Section" });
const pageList = () => within(choose()).queryByRole("combobox", { name: "Page" });
const out = () => within(pane()).getByRole("link", { name: "Open in a tab" });
const options = (select: HTMLElement) =>
  within(select)
    .getAllByRole("option")
    .map((o) => o.textContent);
const searchBox = () => within(pane()).getByRole("combobox", { name: "Search the guides" });

/** Renders `GuidePane` inside a `data-testid="pane"` wrapper. */
function renderPane(props: Parameters<typeof GuidePane>[0] = {}) {
  return render(
    <div data-testid="pane">
      <GuidePane {...props} />
    </div>,
  );
}

/** Renders `GuidePane` with `path` stored in `localStorage` and waits for the `title` article to load. */
async function at(path: string, title: string) {
  localStorage.setItem(GUIDE_KEY, path);
  const server = mockServer();
  renderPane();
  const article = await screen.findByRole("article", { name: title });
  await waitFor(() => expect(sectionList()).toBeDefined());
  return { server, article };
}

describe("GuidePane, by sections", () => {
  it("lists every section and its pages from the index, first of all, and chooses a section, then a page", async () => {
    const server = mockServer();
    renderPane();
    const index = await screen.findByRole("article", { name: "The guides" });
    expect(sent(server, "GET", "/guide/index.json").length).toBeGreaterThan(0);
    expect(
      within(index)
        .getAllByRole("heading", { level: 2 })
        .map((h) => h.textContent),
    ).toEqual(MOCK_GUIDE_SECTIONS.map((s) => s.title));
    expect(within(index).getByRole("link", { name: "Commands" }).getAttribute("href")).toBe(
      "/guide/programming/commands",
    );
    // Section dropdown lists "All guides" followed by every section in index order.
    expect(options(sectionList())).toEqual([
      "All guides",
      "Playing",
      "Building",
      "Programming",
      "Reference",
      "Running a world",
      "For LambdaMOO players",
    ]);
    expect((sectionList() as HTMLSelectElement).value).toBe("/guide/");
    expect(pageList()).toBeNull();
    expect(out().getAttribute("href")).toBe("/guide/");

    // Selecting a section loads its landing page and populates the page dropdown.
    await userEvent.selectOptions(sectionList(), "Programming");
    const landing = await screen.findByRole("article", { name: "Programming" });
    expect(sent(server, "GET", "/guide/programming/").length).toBeGreaterThan(0);
    expect(within(landing).getByRole("link", { name: "Objects" })).toBeDefined();
    expect(options(pageList()!)).toEqual(["Overview", "First steps", "Objects", "Commands"]);
    expect((pageList() as HTMLSelectElement).value).toBe("/guide/programming/");
    expect(localStorage.getItem(GUIDE_KEY)).toBe("/guide/programming/");

    await userEvent.selectOptions(pageList()!, "Commands");
    const page = await screen.findByRole("article", { name: "Commands" });
    expect(sent(server, "GET", "/guide/programming/commands").length).toBeGreaterThan(0);
    expect(within(page).getByRole("heading", { level: 2, name: "Slots" })).toBeDefined();
    expect((pageList() as HTMLSelectElement).value).toBe("/guide/programming/commands");
    expect((sectionList() as HTMLSelectElement).value).toBe("/guide/programming/");
    expect(out().getAttribute("href")).toBe("/guide/programming/commands");
    expect(localStorage.getItem(GUIDE_KEY)).toBe("/guide/programming/commands");
    expect(document.activeElement).toBe(pageList()); // Focus stays on the page dropdown after selection.

    // Sections without child pages omit the page dropdown.
    await userEvent.selectOptions(sectionList(), "Running a world");
    await screen.findByRole("article", { name: "Running a world" });
    expect(pageList()).toBeNull();
  });

  it("shows a page's crumbs, its contents after its title, and its pager, and its contents go to a heading", async () => {
    const { server, article } = await at("/guide/programming/objects", "Objects");
    const crumbs = within(pane()).getByRole("navigation", { name: "Where you are" });
    expect(
      within(crumbs)
        .getAllByRole("link")
        .map((a) => [a.textContent, a.getAttribute("href")]),
    ).toEqual([
      ["The guides", "/guide/"],
      ["Programming", "/guide/programming/"],
    ]);
    const contents = within(article).getByRole("navigation", { name: "On this page" });
    expect(article.firstElementChild?.tagName).toBe("H1");
    expect(article.children[1].tagName).toBe("P"); // Intro paragraph beneath the title.
    expect(article.children[2].contains(contents)).toBe(true); // TOC renders after the title and intro paragraph.
    expect(
      within(contents)
        .getAllByRole("link")
        .map((a) => a.textContent),
    ).toEqual(["Properties", "Reading a property", "A property a variable names", "Names"]);
    // Level-3 heading links nest under their parent level-2 item.
    const properties = within(contents).getByRole("link", { name: "Properties" }).closest("li")!;
    expect(within(properties).getByRole("link", { name: "Reading a property" })).toBeDefined();

    // Clicking a TOC link moves focus to the heading in-pane without refetching or changing the app URL.
    const fetched = sent(server, "GET", "/guide/programming/objects").length;
    const link = within(contents).getByRole("link", { name: "Names" });
    expect(link.getAttribute("href")).toBe("/guide/programming/objects#names");
    await userEvent.click(link);
    const heading = within(article).getByRole("heading", { level: 2, name: "Names" });
    await waitFor(() => expect(document.activeElement).toBe(heading));
    expect(heading.id).toBe("guide-names");
    expect(sent(server, "GET", "/guide/programming/objects")).toHaveLength(fetched);
    expect(location.pathname + location.hash).toBe("/");
    expect(out().getAttribute("href")).toBe("/guide/programming/objects#names"); // "Open in a tab" link includes the heading hash.

    // Pager links to previous and next pages using index titles.
    const pager = within(pane()).getByRole("navigation", { name: "Pages" });
    expect(
      within(pager)
        .getAllByRole("link")
        .map((a) => [a.textContent, a.getAttribute("rel")]),
    ).toEqual([
      ["Previous First steps", "prev"],
      ["Next Commands", "next"],
    ]);
    await userEvent.click(within(pager).getByRole("link", { name: "Next Commands" }));
    const next = await screen.findByRole("article", { name: "Commands" });
    await waitFor(() => expect(document.activeElement).toBe(within(next).getByRole("heading", { level: 1 })));
    expect(out().getAttribute("href")).toBe("/guide/programming/commands");
    const after = within(pane()).getByRole("navigation", { name: "Pages" });
    expect(
      within(after)
        .getAllByRole("link")
        .map((a) => a.textContent),
    ).toEqual(["Previous Objects"]); // Last page in section has no Next link.
    await userEvent.click(within(after).getByRole("link", { name: "Previous Objects" }));
    expect(await screen.findByRole("article", { name: "Objects" })).toBeDefined();

    // Breadcrumbs navigate back to the section landing page and the guide index.
    await userEvent.click(
      within(within(pane()).getByRole("navigation", { name: "Where you are" })).getByRole("link", {
        name: "Programming",
      }),
    );
    expect(await screen.findByRole("article", { name: "Programming" })).toBeDefined();
    await userEvent.click(
      within(within(pane()).getByRole("navigation", { name: "Where you are" })).getByRole("link", {
        name: "The guides",
      }),
    );
    expect(await screen.findByRole("article", { name: "The guides" })).toBeDefined();
  });

  it("keeps the contents as they were left, from page to page: open at first, but on a reference page", async () => {
    const { article } = await at("/guide/programming/objects", "Objects");
    const details = article.querySelector("details")!;
    expect(details.open).toBe(true);
    await userEvent.click(within(details).getByText("On this page"));
    await waitFor(() => expect(details.open).toBe(false));
    await userEvent.selectOptions(pageList()!, "Commands");
    const next = await screen.findByRole("article", { name: "Commands" });
    expect(next.querySelector("details")!.open).toBe(false);
    // Reference pages default to collapsed and track their open state independently from regular pages.
    await userEvent.selectOptions(sectionList(), "Reference");
    await userEvent.selectOptions(await waitFor(() => pageList()!), "Limits");
    const limits = await screen.findByRole("article", { name: "Limits" });
    const theirs = limits.querySelector("details")!;
    expect(theirs.open).toBe(false);
    await userEvent.click(within(theirs).getByText("On this page"));
    await waitFor(() => expect(theirs.open).toBe(true));
    await userEvent.selectOptions(pageList()!, "Builtins");
    const builtins = await screen.findByRole("article", { name: "Builtins" });
    expect(builtins.querySelector("details")!.open).toBe(true);
    await userEvent.selectOptions(sectionList(), "Programming");
    await userEvent.selectOptions(await waitFor(() => pageList()!), "Objects");
    const objects = await screen.findByRole("article", { name: "Objects" });
    expect(objects.querySelector("details")!.open).toBe(false);
  });

  it("opens a link to another page's heading in the pane, at the heading", async () => {
    const { server, article } = await at("/guide/programming/commands", "Commands");
    const link = within(article).getByRole("link", { name: "Properties" });
    expect([link.getAttribute("href"), link.getAttribute("target")]).toEqual([
      "/guide/programming/objects#properties",
      null,
    ]);
    await userEvent.click(link);
    const objects = await screen.findByRole("article", { name: "Objects" });
    expect(sent(server, "GET", "/guide/programming/objects").length).toBeGreaterThan(0);
    const heading = within(objects).getByRole("heading", { level: 2, name: "Properties" });
    await waitFor(() => expect(document.activeElement).toBe(heading));
    expect(out().getAttribute("href")).toBe("/guide/programming/objects#properties");
    expect(location.pathname + location.hash).toBe("/"); // App URL does not change on in-pane navigation.

    // Links to reference builtins jump to the matching heading.
    await userEvent.click(within(objects).getByRole("link", { name: "name_of" }));
    const builtins = await screen.findByRole("article", { name: "Builtins" });
    const entry = within(builtins).getByRole("heading", { level: 2, name: "name_of" });
    await waitFor(() => expect(document.activeElement).toBe(entry));
    expect(entry.id).toBe("guide-name_of");
    expect(out().getAttribute("href")).toBe("/guide/reference/builtins#name_of");
    // Modified clicks (e.g. Ctrl+click) fall through to default browser navigation.
    const crumbs = within(pane()).getByRole("navigation", { name: "Where you are" });
    expect(clickPrevented(within(crumbs).getByRole("link", { name: "Reference" }), { ctrlKey: true })).toBe(false);
    expect(screen.getByRole("article", { name: "Builtins" })).toBe(builtins);
  });

  it("opens an old address at its section's landing page", async () => {
    const server = mockServer();
    serveGuide(
      server,
      '<h1>Old links</h1><p><a href="/guide/building">Building</a> <a href="/guide/programming.md">Programming</a></p>',
    );
    localStorage.setItem(GUIDE_KEY, "/guide/playing/getting-started");
    renderPane();
    const page = await screen.findByRole("article", { name: "Old links" });
    const building = within(page).getByRole("link", { name: "Building" });
    expect(building.getAttribute("href")).toBe("/guide/building/");
    expect(within(page).getByRole("link", { name: "Programming" }).getAttribute("href")).toBe("/guide/programming/");
    await userEvent.click(building);
    await waitFor(() => expect(sent(server, "GET", "/guide/building/").length).toBeGreaterThan(0));
    await waitFor(() => expect(out().getAttribute("href")).toBe("/guide/building/"));
  });

  it("opens the page it remembers, by its path", async () => {
    const { server } = await at("/guide/building/things", "Things");
    expect(sent(server, "GET", "/guide/building/things").length).toBeGreaterThan(0);
    expect((sectionList() as HTMLSelectElement).value).toBe("/guide/building/");
    expect((pageList() as HTMLSelectElement).value).toBe("/guide/building/things");
  });

  it("opens the section of a guide's name it remembered before the sections", async () => {
    const { server } = await at("moderating", "Running a world");
    expect(sent(server, "GET", "/guide/moderating/").length).toBeGreaterThan(0);
    expect((sectionList() as HTMLSelectElement).value).toBe("/guide/moderating/");
    expect(out().getAttribute("href")).toBe("/guide/moderating/");
    expect(localStorage.getItem(GUIDE_KEY)).toBe("/guide/moderating/"); // Migrated to canonical path format.
  });

  it("opens a page the workspace asks for, at its heading, each time it asks", async () => {
    const server = mockServer();
    const { rerender } = render(<GuidePane />);
    await screen.findByRole("article", { name: "The guides" });
    rerender(<GuidePane open={{ address: "/guide/reference/builtins#fork", n: 1 }} />);
    const builtins = await screen.findByRole("article", { name: "Builtins" });
    const fork = within(builtins).getByRole("heading", { level: 2, name: "fork" });
    await waitFor(() => expect(document.activeElement).toBe(fork));
    // Re-triggering with a new `n` re-focuses the same heading.
    fork.blur();
    rerender(<GuidePane open={{ address: "/guide/reference/builtins#fork", n: 2 }} />);
    await waitFor(() => expect(document.activeElement).toBe(fork));
    expect(sent(server, "GET", "/guide/reference/builtins").length).toBeLessThanOrEqual(2); // Fetched once (twice in StrictMode).
  });

  it("starts at the page asked for, if it is asked for as the pane is made", async () => {
    const server = mockServer();
    localStorage.setItem(GUIDE_KEY, "/guide/programming/");
    render(<GuidePane open={{ address: "/guide/reference/builtins#name_of", n: 1 }} />);
    const builtins = await screen.findByRole("article", { name: "Builtins" });
    const entry = within(builtins).getByRole("heading", { level: 2, name: "name_of" });
    await waitFor(() => expect(document.activeElement).toBe(entry));
    expect(sent(server, "GET", "/guide/programming/").length).toBe(0); // Initial `open` prop takes precedence over localStorage.
  });

  // Native anchor targeting the shared guide tab with rel="opener" so the external page hides its "Open Moot" link.
  it("opens the page shown in the guides' tab, at the heading it is scrolled to, with this window for its opener", async () => {
    const { article } = await at("/guide/playing/getting-started", "Getting started");
    const open = vi.spyOn(window, "open");
    const link = () => [out().getAttribute("href"), out().getAttribute("target"), out().getAttribute("rel")];
    expect(link()).toEqual(["/guide/playing/getting-started", GUIDE_TAB, "opener"]);
    expect(clickPrevented(out())).toBe(false);
    expect(open).not.toHaveBeenCalled();

    // Simulate scrolling past "The window" (above viewport top) but before "On a phone".
    const scroller = article.parentElement!;
    const top = (el: Element, y: number) =>
      vi.spyOn(el, "getBoundingClientRect").mockReturnValue(new DOMRect(0, y, 100, 20));
    top(scroller, 100);
    top(within(article).getByRole("heading", { name: "Your first minutes" }), -300);
    top(within(article).getByRole("heading", { name: "The window" }), 90);
    top(within(article).getByRole("heading", { name: "On a phone" }), 400);
    top(within(article).getByRole("heading", { name: "Leaving" }), 600);
    scroller.scrollTop = 500;
    fireEvent.scroll(scroller);
    await waitFor(() => expect(out().getAttribute("href")).toBe("/guide/playing/getting-started#the-window"));
  });

  it("searches the index as it is typed, and opens a heading it finds there", async () => {
    const server = mockServer();
    renderPane();
    await screen.findByRole("article", { name: "The guides" });
    expect(searchBox().getAttribute("aria-expanded")).toBe("false");
    await userEvent.type(searchBox(), "slot");
    const list = within(pane()).getByRole("listbox", { name: "Search results" });
    expect(searchBox().getAttribute("aria-expanded")).toBe("true");
    expect(
      within(list)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Slots Programming › Commands", "Slot types Programming › Commands"]);
    // ArrowDown wraps from the last option to the first; Enter opens the active option.
    await userEvent.keyboard("{ArrowDown}{ArrowDown}");
    expect(searchBox().getAttribute("aria-activedescendant")).toBe(within(list).getAllByRole("option")[1].id);
    await userEvent.keyboard("{ArrowDown}{Enter}");
    const commands = await screen.findByRole("article", { name: "Commands" });
    await waitFor(() =>
      expect(document.activeElement).toBe(within(commands).getByRole("heading", { level: 2, name: "Slots" })),
    );
    expect(sent(server, "GET", "/guide/programming/commands").length).toBeGreaterThan(0);
    expect(searchBox()).toHaveProperty("value", ""); // Search input clears after choosing a result.
    expect(within(pane()).queryByRole("listbox")).toBeNull();
  });

  it("finds a builtin, and opens its entry in the reference", async () => {
    mockServer();
    renderPane();
    await screen.findByRole("article", { name: "The guides" });
    await userEvent.type(searchBox(), "name_of");
    const found = within(pane()).getByRole("option", { name: "name_of Reference › Builtins" });
    expect(within(pane()).getAllByRole("option", { name: /name_of/ })).toHaveLength(1); // Not duplicated by its matching heading.
    await userEvent.click(found);
    const builtins = await screen.findByRole("article", { name: "Builtins" });
    await waitFor(() =>
      expect(document.activeElement).toBe(within(builtins).getByRole("heading", { level: 2, name: "name_of" })),
    );
    expect(out().getAttribute("href")).toBe("/guide/reference/builtins#name_of");
  });

  it("finds pages and sections, says when it finds nothing, and Escape closes the list and goes no further", async () => {
    mockServer();
    const escapes: KeyboardEvent[] = []; // Tracks Escape events that bubble to the document (where the workspace handles them).
    const outside = vi.fn((e: KeyboardEvent) => e.key === "Escape" && escapes.push(e));
    document.addEventListener("keydown", outside);
    try {
      renderPane();
      await screen.findByRole("article", { name: "The guides" });
      await userEvent.type(searchBox(), "refer");
      expect(within(pane()).getByRole("option", { name: "Reference Section" })).toBeDefined();
      await userEvent.clear(searchBox());
      await userEvent.type(searchBox(), "getting");
      expect(
        within(within(pane()).getByRole("listbox"))
          .getAllByRole("option")
          .map((o) => o.textContent),
      ).toEqual(["Getting started Playing", "Getting about Playing"]);
      await userEvent.type(searchBox(), " zebra");
      expect(within(pane()).getByRole("status").textContent).toBe("Nothing matches that. Try other words.");
      await userEvent.keyboard("{Escape}");
      expect(within(pane()).queryByRole("status")).toBeNull();
      expect(searchBox()).toHaveProperty("value", "getting zebra"); // First Escape closes the popup without clearing the query.
      expect(escapes).toHaveLength(0);
      await userEvent.keyboard("{Escape}"); // Second Escape bubbles to the workspace.
      expect(escapes).toHaveLength(1);
      expect(searchBox()).toHaveProperty("value", "getting zebra"); // Native search-input Escape clearing is suppressed.
    } finally {
      document.removeEventListener("keydown", outside);
    }
  });

  it("says so when the server has no such page, or no guides at all", async () => {
    localStorage.setItem(GUIDE_KEY, "knitting");
    const server = mockServer();
    renderPane();
    expect(await screen.findByText("There is no such guide. Choose another.")).toBeDefined();
    expect(sent(server, "GET", "/guide/knitting/").length).toBeGreaterThan(0);

    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, b) =>
      url.pathname.startsWith("/guide/") ? notFound() : handle(method, url, b),
    );
    await waitFor(() => expect(sectionList()).toBeDefined());
    await userEvent.selectOptions(sectionList(), "Playing");
    expect(await screen.findByText("This server has no guides yet.")).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says why it could not fetch the guides", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    renderPane();
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Could not fetch the list of guides: Could not reach the server.",
    );
    expect(within(pane()).queryByRole("navigation", { name: "Guides" })).toBeNull();
    expect(within(pane()).queryByRole("combobox", { name: "Search the guides" })).toBeNull();
  });

  it("says why it could not fetch a page", async () => {
    localStorage.setItem(GUIDE_KEY, "/guide/playing/talking");
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    renderPane();
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Could not fetch the guide: Could not reach the server.",
    );
  });

  it("fetches nothing until it is first shown", async () => {
    const server = mockServer();
    const { rerender } = render(<GuidePane active={false} />);
    await new Promise((done) => setTimeout(done, 20));
    expect(server.requests.filter((r) => r.path.startsWith("/guide/"))).toHaveLength(0);
    rerender(<GuidePane active />);
    expect(await screen.findByRole("article", { name: "The guides" })).toBeDefined();
    rerender(<GuidePane active={false} />);
    expect(screen.getByRole("article", { name: "The guides" })).toBeDefined(); // Loaded content stays mounted when hidden.
  });
});

describe("GuidePane, a reference page's filter", () => {
  const filterBox = () => within(pane()).getByRole("searchbox", { name: "Filter" });
  const descriptions = () => within(pane()).getByRole("checkbox", { name: "Search descriptions too" });
  /** Returns visible `h2` entry headings (filtered-out entries are hidden from accessibility queries). */
  const entries = (article: HTMLElement) =>
    within(article)
      .queryAllByRole("heading", { level: 2 })
      .map((h) => h.textContent);
  const count = () => within(pane()).getByRole("status").textContent;
  const ALL = MOCK_BUILTINS.length;

  it("is on a page of the reference with entries, and on no other page", async () => {
    const { article } = await at("/guide/reference/builtins", "Builtins");
    expect(filterBox().getAttribute("placeholder")).toBe("Filter");
    expect(descriptions()).toHaveProperty("checked", false);
    expect(entries(article)).toHaveLength(ALL);
    expect(count()).toBe(""); // Status count stays empty until a filter query is entered.
    // Filter input renders between the title and the TOC.
    const box = filterBox();
    expect(within(article).getByRole("heading", { level: 1 }).compareDocumentPosition(box)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(article.querySelector("details")!.compareDocumentPosition(box)).toBe(Node.DOCUMENT_POSITION_PRECEDING);
    // Reference TOC starts collapsed because filtering is the primary lookup tool.
    expect(article.querySelector("details")!.open).toBe(false);

    await userEvent.selectOptions(pageList()!, "Limits");
    await screen.findByRole("article", { name: "Limits" });
    expect(filterBox()).toBeDefined();
    await userEvent.selectOptions(sectionList(), "Programming");
    await userEvent.selectOptions(await waitFor(() => pageList()!), "Commands");
    await screen.findByRole("article", { name: "Commands" });
    expect(within(pane()).queryByRole("searchbox", { name: "Filter" })).toBeNull();
    await userEvent.selectOptions(sectionList(), "Reference");
    await screen.findByRole("article", { name: "Reference" }); // Section landing pages have no entries to filter.
    expect(within(pane()).queryByRole("searchbox", { name: "Filter" })).toBeNull();
  });

  it("keeps the entries whose heading has every word typed, ignoring case, counts them, and keeps the focus", async () => {
    const { article } = await at("/guide/reference/builtins", "Builtins");
    await userEvent.click(filterBox());
    await userEvent.keyboard("name");
    expect(entries(article)).toEqual(["name_of"]);
    expect(count()).toBe(`1 of ${ALL}`);
    expect(filterBox().getAttribute("aria-describedby")).toBe(within(pane()).getByRole("status").id);
    expect(document.activeElement).toBe(filterBox());
    // Matching entry bodies stay visible while non-matching ones and the TOC are hidden.
    const nameOf =
      "Returns what the object's get_display_name returns, or its name if that verb raises an error or doesn't return a string.";
    expect(within(article).getByText(nameOf).closest("[hidden]")).toBeNull();
    expect(within(article).getByText("Tells a player a line.").closest("[hidden]")).not.toBeNull();
    expect(within(article).queryByRole("navigation", { name: "On this page" })).toBeNull();
    expect(within(article).getByText("Every builtin, A to Z.")).toBeDefined(); // Intro text stays visible while filtering.

    await userEvent.clear(filterBox());
    await userEvent.keyboard("PLAYERS");
    expect(entries(article)).toEqual(["connected_players", "players"]);
    expect(count()).toBe(`2 of ${ALL}`);
    await userEvent.clear(filterBox());
    await userEvent.keyboard("set perms");
    expect(entries(article)).toEqual(["set_task_perms"]); // Requires all words to match (excludes `setprop`).
    await userEvent.keyboard("zz");
    expect(entries(article)).toEqual([]);
    expect(count()).toBe(`0 of ${ALL}`);
    expect(document.activeElement).toBe(filterBox());

    // Clearing the filter restores all entries and the TOC.
    await userEvent.clear(filterBox());
    expect(entries(article)).toHaveLength(ALL);
    expect(count()).toBe("");
    expect(within(article).getByRole("navigation", { name: "On this page" })).toBeDefined();
  });

  it("searches the entries' text too, with Search descriptions too", async () => {
    const { article } = await at("/guide/reference/builtins", "Builtins");
    await userEvent.type(filterBox(), "prototype");
    expect(entries(article)).toEqual([]);
    await userEvent.click(descriptions());
    expect(entries(article)).toEqual(["chparent", "create", "parent"]);
    expect(count()).toBe(`3 of ${ALL}`);
    await userEvent.click(descriptions());
    expect(count()).toBe(`0 of ${ALL}`);
  });

  it("empties with Escape, which goes no further while there is something to empty", async () => {
    const escapes: KeyboardEvent[] = [];
    const outside = (e: KeyboardEvent) => e.key === "Escape" && escapes.push(e);
    document.addEventListener("keydown", outside);
    try {
      const { article } = await at("/guide/reference/builtins", "Builtins");
      await userEvent.type(filterBox(), "fork");
      expect(entries(article)).toEqual(["fork"]);
      await userEvent.keyboard("{Escape}");
      expect(filterBox()).toHaveProperty("value", "");
      expect(entries(article)).toHaveLength(ALL);
      expect(document.activeElement).toBe(filterBox());
      expect(escapes).toHaveLength(0);
      await userEvent.keyboard("{Escape}"); // With an empty filter, Escape bubbles to the workspace.
      expect(escapes).toHaveLength(1);
    } finally {
      document.removeEventListener("keydown", outside);
    }
  });

  it("is cleared by a link to an entry, from the search, the workspace or another page, which lands on it", async () => {
    mockServer();
    localStorage.setItem(GUIDE_KEY, "/guide/reference/builtins");
    const { rerender } = render(
      <div data-testid="pane">
        <GuidePane />
      </div>,
    );
    const article = await screen.findByRole("article", { name: "Builtins" });
    await waitFor(() => expect(filterBox()).toBeDefined());

    // Via guide search.
    await userEvent.type(filterBox(), "fork");
    await userEvent.type(within(pane()).getByRole("combobox", { name: "Search the guides" }), "name_of{Enter}");
    const nameOf = within(article).getByRole("heading", { level: 2, name: "name_of" });
    await waitFor(() => expect(document.activeElement).toBe(nameOf));
    expect(filterBox()).toHaveProperty("value", "");
    expect(entries(article)).toHaveLength(ALL);

    // Via workspace `open` prop (e.g. from editor completion).
    await userEvent.type(filterBox(), "fork");
    rerender(
      <div data-testid="pane">
        <GuidePane open={{ address: "/guide/reference/builtins#make_text", n: 1 }} />
      </div>,
    );
    const makeText = within(article).getByRole("heading", { level: 2, name: "make_text" });
    await waitFor(() => expect(document.activeElement).toBe(makeText));
    expect(filterBox()).toHaveProperty("value", "");

    // Via an incoming link from another guide page while a filter is active.
    await userEvent.type(filterBox(), "fork");
    await userEvent.selectOptions(sectionList(), "Programming");
    await userEvent.selectOptions(await waitFor(() => pageList()!), "Objects");
    const objects = await screen.findByRole("article", { name: "Objects" });
    await userEvent.click(within(objects).getByRole("link", { name: "getprop" }));
    const builtins = await screen.findByRole("article", { name: "Builtins" });
    const getprop = within(builtins).getByRole("heading", { level: 2, name: "getprop" });
    await waitFor(() => expect(document.activeElement).toBe(getprop));
    expect(filterBox()).toHaveProperty("value", "");
  });

  it("leaves the pane's search to headings, page titles and builtins' names: never what a page says", async () => {
    await at("/guide/reference/builtins", "Builtins");
    await userEvent.type(within(pane()).getByRole("combobox", { name: "Search the guides" }), "prototype");
    expect(within(pane()).getByText("Nothing matches that. Try other words.")).toBeDefined();
  });
});
