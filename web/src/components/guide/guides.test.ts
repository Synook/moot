// Tests for guide URL parsing, remembered-path migration, index validation, and search ranking.

import { describe, expect, it } from "vitest";
import { mockGuideIndex } from "../../mock/server";
import { guideAddress, guideIndexOf, rememberedAddress, searchGuides, titleOf } from "./guides";

const at = (href: string) => guideAddress(new URL(href, location.origin));

describe("guideAddress", () => {
  it("names a page, a section's landing page and the index, at a heading too", () => {
    expect(at("/guide/programming/commands#slots")).toEqual({ path: "/guide/programming/commands", id: "slots" });
    expect(at("/guide/programming/commands.md")).toEqual({ path: "/guide/programming/commands", id: null });
    expect(at("/guide/programming/")).toEqual({ path: "/guide/programming/", id: null });
    expect(at("/guide/reference/builtins#name_of")).toEqual({ path: "/guide/reference/builtins", id: "name_of" });
    expect(at("/guide/")).toEqual({ path: "/guide/", id: null });
    expect(at("/guide")).toEqual({ path: "/guide/", id: null });
  });

  it("names a section's landing page for an old address, with .md or without", () => {
    for (const old of ["/guide/building", "/guide/building.md", "/guide/building/"]) {
      expect(at(old)).toEqual({ path: "/guide/building/", id: null });
    }
    expect(at("/guide/building#digging")).toEqual({ path: "/guide/building/", id: "digging" });
  });

  it("names nothing elsewhere, nor anything of the guides' but their pages, nor an id that is not one", () => {
    expect(at("https://example.org/guide/playing/")).toBeNull();
    expect(at("/terms")).toBeNull();
    expect(at("/guide/guide.css")).toBeNull();
    expect(at("/guide/index.json")).toBeNull();
    expect(at("/guide/a/b/c")).toBeNull();
    expect(at("/guide/Playing/")).toBeNull();
    expect(at('/guide/playing/#a"]b')).toEqual({ path: "/guide/playing/", id: null });
    expect(at("/guide/playing/#%E0%A4%A")).toEqual({ path: "/guide/playing/", id: null });
  });
});

describe("rememberedAddress", () => {
  it("reads a path, and a guide's name the pane remembered before the sections as its section", () => {
    expect(rememberedAddress("/guide/programming/objects")).toEqual({ path: "/guide/programming/objects", id: null });
    expect(rememberedAddress("programming")).toEqual({ path: "/guide/programming/", id: null });
    expect(rememberedAddress("lambdamoo")).toEqual({ path: "/guide/lambdamoo/", id: null });
    expect(rememberedAddress(null)).toBeNull();
    expect(rememberedAddress("https://example.org/guide/playing/")).toBeNull();
    expect(rememberedAddress("Not a name")).toBeNull();
  });
});

describe("guideIndexOf", () => {
  it("keeps what the index has, and leaves out what is not a section, page, heading or builtin", () => {
    const index = guideIndexOf({
      sections: [
        {
          slug: "programming",
          title: "Programming",
          path: "/guide/programming/",
          headings: [{ id: "first", title: "First", level: 2 }, { id: "bad id" }],
          pages: [
            {
              slug: "commands",
              title: "Commands",
              path: "/guide/programming/commands",
              headings: [
                { id: "slots", title: "Slots", level: 2 },
                { id: "types", title: "Types", level: 3 },
                { id: "bad id", title: "Bad", level: 2 },
                { id: "untitled", level: 2 },
              ],
            },
            { slug: "elsewhere", title: "Elsewhere", path: "https://example.org/" },
            "not a page",
          ],
        },
        { slug: "nameless", path: "/guide/nameless/" },
        null,
      ],
      builtins: [
        { name: "name_of", path: "/guide/reference/builtins#name_of" },
        { name: "evil", path: "javascript:alert(1)" },
        { name: "" },
      ],
    });
    expect(index).toEqual({
      sections: [
        {
          slug: "programming",
          title: "Programming",
          path: "/guide/programming/",
          headings: [{ id: "first", title: "First", level: 2 }], // Headings on the section landing page.
          pages: [
            {
              slug: "commands",
              title: "Commands",
              path: "/guide/programming/commands",
              headings: [
                { id: "slots", title: "Slots", level: 2 },
                { id: "types", title: "Types", level: 3 },
              ],
            },
          ],
        },
      ],
      builtins: [{ name: "name_of", path: "/guide/reference/builtins#name_of" }],
    });
    expect(guideIndexOf("nonsense")).toEqual({ sections: [], builtins: [] });
    expect(titleOf(index, "/guide/programming/commands")).toBe("Commands");
    expect(titleOf(index, "/guide/programming/")).toBe("Programming");
    expect(titleOf(index, "/guide/programming/missing")).toBeNull();
  });
});

describe("searchGuides", () => {
  const index = guideIndexOf(mockGuideIndex());
  const found = (query: string) => searchGuides(index, query).map((r) => [r.kind, r.title, r.where]);

  it("finds a builtin, a page, a section and a heading by every word typed, ignoring case", () => {
    expect(found("name_of")).toEqual([["builtin", "name_of", "Reference › Builtins"]]); // Not duplicated as a heading.
    expect(found("COMMANDS")).toEqual([["page", "Commands", "Programming"]]);
    expect(found("reference")).toEqual([["section", "Reference", "Section"]]);
    expect(found("property variable")).toEqual([["heading", "A property a variable names", "Programming › Objects"]]);
    expect(found("  ")).toEqual([]);
    expect(found("zebra")).toEqual([]);
  });

  it("puts the name itself first, then those that start with it, then a word that does, then the rest", () => {
    expect(found("slot")).toEqual([
      ["heading", "Slots", "Programming › Commands"],
      ["heading", "Slot types", "Programming › Commands"],
    ]);
    expect(found("names").map(([, title]) => title)).toEqual(["Names", "A property a variable names"]);
    expect(found("name").map(([, title]) => title)).toEqual(["name_of", "Names", "A property a variable names"]);
    expect(found("getting").map(([, title]) => title)).toEqual(["Getting started", "Getting about"]);
  });

  it("opens each where it is", () => {
    const [builtin] = searchGuides(index, "name_of");
    expect(builtin.address).toEqual({ path: "/guide/reference/builtins", id: "name_of" });
    const [heading] = searchGuides(index, "slots");
    expect(heading.address).toEqual({ path: "/guide/programming/commands", id: "slots" });
    const [section] = searchGuides(index, "building");
    expect(section.address).toEqual({ path: "/guide/building/", id: null });
    // Heading on a section landing page that has no child pages.
    expect(found("quota")).toEqual([["heading", "Quota", "Running a world"]]);
    expect(searchGuides(index, "quota")[0].address).toEqual({ path: "/guide/moderating/", id: "quota" });
  });
});
