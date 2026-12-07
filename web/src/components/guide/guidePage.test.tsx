// Tests for HTML sanitization, heading ID prefixing, nav extraction, and link rewriting in `renderGuide` and `GuidePane`.

import { render, screen, within } from "@testing-library/react";
import type { ReactElement, ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { guidePage } from "../../mock/server";
import { GuidePane } from "./GuidePane";
import { renderGuide } from "./guidePage";
import { mockServer } from "../../test/helpers";
import type { MockServer } from "../../mock/server";

/** Overrides the mock server to return a custom guide page for every `/guide/*` route except `index.json`. */
function serveGuide(server: MockServer, body: string, above = ""): void {
  const handle = server.handle.bind(server);
  vi.spyOn(server, "handle").mockImplementation((method, url, b) =>
    url.pathname.startsWith("/guide/") && url.pathname !== "/guide/index.json"
      ? [200, guidePage("A guide", body, above)]
      : handle(method, url, b),
  );
}

const PAGE = "/guide/programming/commands";

describe("renderGuide", () => {
  it("takes the title from the first heading, and keeps a table cell's span", () => {
    const page = guidePage("x", '<h1>Rooms</h1><table><tr><td colspan="2" style="x">wide</td></tr></table>').text;
    const { title, head, body } = renderGuide(page, PAGE, vi.fn());
    expect(title).toBe("Rooms");
    render(<div>{[...head, ...body]}</div>);
    expect(screen.getByRole("cell", { name: "wide" }).getAttribute("colspan")).toBe("2");
    expect(screen.getByRole("cell", { name: "wide" }).getAttribute("style")).toBeNull();
  });

  it("keeps a heading's id, for the pane's own, and no other id", () => {
    const page = guidePage(
      "x",
      [
        '<h1 id="commands">Commands</h1>',
        '<h2 id="slots" class="x">Slots</h2>',
        '<h3 id="name_of">name_of</h3>',
        '<h2 id="a b&quot;]">Odd</h2>',
        '<p id="root">Not a heading.</p>',
      ].join("\n"),
    ).text;
    const { head, body } = renderGuide(page, PAGE, vi.fn());
    render(<div data-testid="page">{[...head, ...body]}</div>);
    const ids = Array.from(screen.getByTestId("page").querySelectorAll("[id]"), (el) => [el.localName, el.id]);
    expect(ids).toEqual([
      ["h1", "guide-commands"],
      ["h2", "guide-slots"],
      ["h3", "guide-name_of"],
    ]);
    expect(screen.getByRole("heading", { name: "Slots" }).getAttribute("class")).toBeNull();
    expect(screen.getByText("Not a heading.").id).toBe("");
  });

  it("draws its crumbs, contents and pager apart, wherever they are: their links alone, and the contents' lists", () => {
    const follow = vi.fn();
    const crumbs =
      '<nav class="crumbs" aria-label="Where you are" style="x"><button>Menu</button><a href="/guide/" onclick="x">' +
      'All guides</a> › <a href="/guide/programming/">Programming</a><a href="https://evil.example/">Elsewhere</a></nav>';
    const toc =
      '<nav class="toc" data-x="y"><p>Ignored</p><ul class="list"><li><a href="#patterns">Patterns</a></li>' +
      '<li><a href="#slots" style="x">Slots</a><ul><li><a href="#slot-types">Slot types</a>' +
      "<script>window.pwned = true</script></li></ul></li></ul></nav>";
    const pager =
      '<nav class="pager"><a rel="prev" href="/guide/programming/objects">← Objects</a>' +
      '<a rel="next" href="/guide/programming/events" class="x">Events →</a></nav>';
    const page = guidePage(
      "Commands",
      `<h1>Commands</h1>\n${toc}\n<p>What a player types.</p>\n<h2 id="patterns">Patterns</h2>\n${pager}`,
      crumbs,
    ).text;
    const drawn = renderGuide(page, PAGE, follow);
    expect(drawn.crumbs).toEqual([
      { address: { path: "/guide/", id: null }, text: "All guides" },
      { address: { path: "/guide/programming/", id: null }, text: "Programming" },
    ]);
    expect(drawn.prev).toEqual({ address: { path: "/guide/programming/objects", id: null }, text: "← Objects" });
    expect(drawn.next).toEqual({ address: { path: "/guide/programming/events", id: null }, text: "Events →" });

    // TOC retains only lists and same-page heading links, routed through `follow`.
    render(<nav aria-label="On this page">{drawn.toc}</nav>);
    const contents = screen.getByRole("navigation", { name: "On this page" });
    expect(contents.textContent).toBe("PatternsSlotsSlot types");
    expect(contents.querySelectorAll("script, p")).toHaveLength(0);
    expect(Array.from(contents.querySelectorAll("*")).flatMap((el) => el.getAttributeNames())).toEqual([
      "href",
      "href",
      "href",
    ]);
    const slots = within(contents).getByRole("link", { name: "Slots" });
    expect(slots.getAttribute("href")).toBe(`${PAGE}#slots`);
    slots.click();
    expect(follow).toHaveBeenCalledWith({ path: PAGE, id: "slots" });
    expect((window as { pwned?: boolean }).pwned).toBeUndefined();

    // Extracted nav elements are stripped from the main page body.
    render(<div data-testid="page">{[...drawn.head, ...drawn.body]}</div>);
    const body = screen.getByTestId("page");
    expect(body.textContent).not.toContain("Patterns Slots");
    expect(body.textContent).not.toContain("Objects");
    expect(
      within(body)
        .getAllByRole("heading")
        .map((h) => h.textContent),
    ).toEqual(["Commands", "Patterns"]);
    // `head` contains the `h1` and its optional intro paragraph so the TOC can be placed after them.
    const types = (nodes: ReactNode[]) =>
      nodes.filter((n) => typeof n !== "string").map((n) => (n as ReactElement).type);
    expect(types(drawn.head)).toEqual(["h1", "p"]);
    const bare = renderGuide(guidePage("x", "<h1>A</h1>\n<h2>B</h2><p>C</p>").text, "/guide/a/b", vi.fn());
    expect(types(bare.head)).toEqual(["h1"]); // Without an intro paragraph, `head` contains only the `h1`.
  });

  it("finds the navs inside the page's main too, and draws none where a page has none", () => {
    const inside = renderGuide(
      guidePage(
        "x",
        '<nav class="crumbs"><a href="/guide/">All guides</a></nav><h1>A</h1><p>Text.</p>' +
          '<nav class="pager"><a rel="next" href="/guide/a/b">B</a></nav>',
      ).text,
      "/guide/a/",
      vi.fn(),
    );
    expect(inside.crumbs.map((c) => c.text)).toEqual(["All guides"]);
    expect(inside.next?.address.path).toBe("/guide/a/b");
    expect(inside.head.filter((n) => typeof n !== "string").map((n) => (n as ReactElement).type)).toEqual(["h1", "p"]);
    const none = renderGuide(guidePage("x", "<h1>A</h1><p>Text.</p>").text, "/guide/a/", vi.fn());
    expect([none.crumbs, none.toc, none.prev, none.next]).toEqual([[], null, null, null]);
  });

  it("takes what follows the title apart into entries, one from each level 2 heading of the page's own", () => {
    const page = guidePage(
      "Builtins",
      [
        "<h1>Builtins</h1>",
        "<p>Every builtin.</p>",
        "<p>A to Z.</p>",
        '<h2 id="ask"><code>ask</code></h2>',
        "<p>Asks a <em>question</em>.</p><script>secret()</script>",
        '<h3 id="ask-who">Who</h3><ul><li>one</li><li>two</li></ul>',
        '<h2 id="fail">fail</h2>',
        "<pre><code>fail(message)</code></pre>",
        "<section><h2>Within</h2></section>",
      ].join("\n"),
      "",
      true,
    ).text;
    const { intro, entries, body } = renderGuide(page, "/guide/reference/builtins", vi.fn());
    expect(entries.map((e) => [e.heading, e.text])).toEqual([
      ["ask", "ask Asks a question. Who one two"],
      ["fail", "fail fail(message) Within"], // Nested headings inside elements do not start new entries.
    ]);
    render(<div data-testid="intro">{intro}</div>);
    expect(screen.getByTestId("intro").textContent?.trim()).toBe("A to Z."); // Content between `head` and the first `h2`.
    expect(intro.length + entries.reduce((n, e) => n + e.nodes.length, 0)).toBe(body.length); // `intro` + entries cover all of `body`.
    expect(renderGuide(guidePage("x", "<h1>A</h1><p>B</p>").text, "/guide/a/", vi.fn()).entries).toEqual([]);
  });

  it("follows a link to a page of the guides, old addresses too, and leaves one elsewhere to a tab of its own", () => {
    const follow = vi.fn();
    const page = guidePage(
      "x",
      '<h1>Links</h1><p><a href="/guide/building">Old</a> <a href="/guide/building.md">Old file</a> ' +
        '<a href="objects#properties">Near</a> <a href="#slots">Here</a> <a href="/guide/guide.css">Not a page</a></p>',
    ).text;
    const { head, body } = renderGuide(page, PAGE, follow);
    render(<div>{[...head, ...body]}</div>);
    const href = (name: string) => screen.getByRole("link", { name }).getAttribute("href");
    expect([href("Old"), href("Old file"), href("Near"), href("Here")]).toEqual([
      "/guide/building/",
      "/guide/building/",
      "/guide/programming/objects#properties",
      `${PAGE}#slots`,
    ]);
    expect(screen.getByRole("link", { name: "Not a page" }).getAttribute("target")).toBe("_blank");
    screen.getByRole("link", { name: "Near" }).click();
    expect(follow).toHaveBeenCalledWith({ path: "/guide/programming/objects", id: "properties" });
  });
});

describe("GuidePane's page", () => {
  it("draws only what a guide is made of: no script, style, frame, handler or address that is not the web", async () => {
    const server = mockServer();
    serveGuide(
      server,
      [
        '<h1 onclick="alert(1)" style="color: red" class="big">Tricks</h1>',
        '<p>Hello<script>window.pwned = true</script> <img src="x" onerror="window.pwned = true" alt="a picture">.</p>',
        '<iframe src="https://evil.example/"></iframe><style>body { display: none }</style>',
        '<p><a href="javascript:window.pwned = true">click</a> <a href="https://example.org/docs">docs</a></p>',
        '<form action="/api/logout" method="post"><button>Log out</button></form>',
        "<p><blink>wrapped</blink> <!-- a comment --></p>",
        '<nav class="other"><a href="/guide/playing/">A nav of no kind</a><button>Press</button></nav>',
      ].join("\n"),
    );
    localStorage.setItem("moot.guide", "/guide/playing/talking");
    render(<GuidePane />);
    const guide = await screen.findByRole("article", { name: "Tricks" });
    expect(guide.querySelectorAll("script, style, iframe, img, form, button, blink, nav")).toHaveLength(0);
    expect(Array.from(guide.querySelectorAll("*")).flatMap((el) => el.getAttributeNames())).toEqual([
      "href",
      "target",
      "rel",
      "href",
    ]);
    expect(guide.textContent).toContain("Hello a picture.");
    expect(within(guide).getByText("click").tagName).toBe("SPAN");
    const docs = within(guide).getByRole("link", { name: "docs" });
    expect([docs.getAttribute("href"), docs.getAttribute("target"), docs.getAttribute("rel")]).toEqual([
      "https://example.org/docs",
      "_blank",
      "noopener noreferrer",
    ]);
    expect(within(guide).getByText("wrapped").tagName).toBe("SPAN");
    expect(within(guide).getByRole("link", { name: "A nav of no kind" }).getAttribute("href")).toBe("/guide/playing/");
    expect((window as { pwned?: boolean }).pwned).toBeUndefined();
  });
});
