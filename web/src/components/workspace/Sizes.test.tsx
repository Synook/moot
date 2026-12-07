// CSS contract tests for the unified control size scale (`--control-lg` 44px, `--control` 32px,
// `--control-min` 24px defined in global.css), chip pill alignment, and compact mobile header layout
// (rendered dimensions are verified in E2E).

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { ALICE, CHATTERBOX, ROOM, type MockServer } from "../../mock/server";
import {
  codeView,
  cssMedia,
  cssRule,
  cssRules,
  make,
  mockServer,
  searchAndChoose,
  sources,
  startIn,
  stylesheet,
  stylesheets,
} from "../../test/helpers";
import { GuidePane } from "../guide/GuidePane";
import { ObjectBrowser } from "../objects/ObjectBrowser";
import { VerbEditor } from "../editor/VerbEditor";

/** Expected control-size CSS custom properties defined in global.css. */
const SCALE = {
  "--control-lg": "2.75rem", // 44px
  "--control": "2rem", // 32px
  "--control-min": "1.5rem", // 24px
  "--control-gap": "0.5rem", // 8px
  "--icon": "1rem", // 16px
};

/** Returns declarations for the first rule matching `selector` in `css`. */
const ruleFor = (css: string, selector: string) => {
  const found = cssRules(css).find((r) => r.selector === selector);
  if (!found) throw new Error(`no rule for ${selector}`);
  return found.declarations;
};

describe("the size scale", () => {
  it("is defined once, in global.css, and nowhere else", async () => {
    const sheets = await stylesheets();
    const root = cssRule(sheets["styles/global.css"], ":root");
    expect(Object.fromEntries(Object.keys(SCALE).map((name) => [name, root[name]]))).toEqual(SCALE);
    const elsewhere = Object.entries(sheets).flatMap(([file, css]) =>
      cssRules(css)
        .filter((r) => !(file === "styles/global.css" && r.selector === ":root"))
        .flatMap((r) => Object.keys(r.declarations).filter((p) => p in SCALE).map((p) => `${file} ${r.selector} ${p}`)),
    );
    expect(elsewhere).toEqual([]);
  });

  it("sizes the shared controls: buttons, icons, links, fields, menus, checkboxes", async () => {
    const css = await stylesheet("../styles/global.css");
    expect(ruleFor(css, ".button")["min-height"]).toBe("var(--control)");
    expect(ruleFor(css, ".button.large")["min-height"]).toBe("var(--control-lg)");
    expect(ruleFor(css, ".icon-button")).toMatchObject({
      width: "var(--control)",
      "min-width": "var(--control)",
      height: "var(--control)",
      "min-height": "var(--control)",
    });
    expect(ruleFor(css, ".icon-button > svg")).toEqual({ width: "var(--icon)", height: "var(--icon)" });
    expect(ruleFor(css, "button.link")).toEqual({
      "min-width": "var(--control-min)",
      "min-height": "var(--control-min)",
    });
    expect(ruleFor(css, ".field")["min-height"]).toBe("var(--control)");
    expect(ruleFor(css, ".menu-item")["min-height"]).toBe("var(--control)");
    // Checkboxes and radios use a 24px hit area with a 16px visual indicator.
    expect(ruleFor(css, 'input[type="checkbox"],\ninput[type="radio"]')).toMatchObject({
      appearance: "none",
      width: "var(--control-min)",
      height: "var(--control-min)",
    });
    expect(ruleFor(css, 'input[type="checkbox"]::before,\ninput[type="radio"]::before')).toMatchObject({
      width: "var(--icon)",
      height: "var(--icon)",
    });
  });

  it("gives the primary controls the largest size: the command line, the tabs, the editor's Save", async () => {
    const workspace = await stylesheet("Workspace.module.css");
    expect(ruleFor(workspace, ".tab")["min-height"]).toBe("var(--control-lg)");
    expect(ruleFor(workspace, ".paneTab")["min-height"]).toBe("var(--control-lg)");
    expect(ruleFor(workspace, ".editorTab .paneTab")["min-height"]).toBe("var(--control)"); // open editor tab strip uses standard control height
    expect(ruleFor(await stylesheet("Console.module.css"), ".command")["min-height"]).toBe("var(--control-lg)");
    expect((await sources())["editor/EvalLine.tsx"]).toContain('minHeight: "var(--control-lg)"'); // CodeMirror eval input
    expect(ruleFor(await stylesheet("VerbEditor.module.css"), ".toolbar > :global(.button)")["min-height"]).toBe(
      "var(--control-lg)",
    );
  });

  it("gives the rest the next size: chips, the section links, the fold, a row's lines", async () => {
    expect(ruleFor(await stylesheet("ObjChip.module.css"), ".chip")["min-height"]).toBe("var(--control)");
    const browser = await stylesheet("ObjectBrowser.module.css");
    for (const selector of [".foldToggle", ".propName", ".valueRow", ".verbLine"]) {
      expect(ruleFor(browser, selector)["min-height"], selector).toBe("var(--control)");
    }
    expect(ruleFor(browser, ".facts dt")["line-height"]).toBe("var(--control)");
    expect(ruleFor(await stylesheet("Console.module.css"), ".exitsRow .exit")["min-height"]).toBe("var(--control)");
  });

  it("gives no control a height of its own, only the scale's", async () => {
    const control = /(button|\.link|\.chip|\.tab\b|\.paneTab|\.toggle|\.exit\b|\.sectionLink|\.menu-item|input|select)/;
    const sized = Object.entries(await stylesheets()).flatMap(([file, css]) =>
      cssRules(css)
        .filter((r) => control.test(r.selector) && !r.selector.includes("::"))
        .flatMap((r) =>
          ["height", "min-height"]
            .filter((p) => r.declarations[p] !== undefined)
            .filter((p) => !/^(var\(--control|var\(--icon|0$|auto$|100%$|max-content$|1px$)/.test(r.declarations[p]))
            .map((p) => `${file} ${r.selector} ${p}: ${r.declarations[p]}`),
        ),
    );
    expect(sized).toEqual([]);
  });

  it("is the same on every device: no size is set by the pointer, or by hover", async () => {
    const sheets = await stylesheets();
    for (const [file, css] of Object.entries(sheets)) {
      for (const query of ["(pointer: coarse)", "(pointer: fine)", "(any-pointer: coarse)", "(hover: none)"]) {
        const { inside } = cssMedia(css, query);
        expect(inside, `${file} ${query}`).not.toMatch(/--control|min-height|min-width|(^|\s)(height|width):/);
      }
      expect(cssMedia(css, "(hover: hover)").inside, file).not.toMatch(/min-height|min-width|(^|\s)(height|width):/);
    }
  });

  it("makes each Save a large control: the verb editor's, and the Settings form's", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const { unmount } = render(<VerbEditor target={{ object: ROOM, verb: "look", seq: 1 }} />);
    await codeView();
    expect(screen.getByRole("button", { name: /^Save verb/ }).classList).toContain("large");
    unmount();
    server.session = server.accounts.find((a) => a.login === "alice")!;
    const polly = make(server, { parent: CHATTERBOX, name: "Polly", where: "here" });
    render(<ObjectBrowser me={{ login: "alice", player: ALICE, name: "Alice" }} onOpenVerb={vi.fn()} />);
    await searchAndChoose("Polly", `Polly #${polly.id}`);
    const settings = await screen.findByRole("form", { name: "Settings of Polly" });
    expect(within(settings).getByRole("button", { name: "Save settings" }).classList).toContain("large");
    expect((await sources())["components/editor/TextEditor.tsx"]).toContain("button primary large");
  });
});

describe("pills", () => {
  it("draws a chip's pill behind it, inset from its hit area, so that its ends are round", async () => {
    const chip = await stylesheet("ObjChip.module.css");
    // Pill background renders via ::before inset rather than transparent borders to keep circular end caps.
    expect(ruleFor(chip, ".chip")).toMatchObject({
      position: "relative",
      isolation: "isolate",
      padding: "0.3125rem 0.5em",
      border: "0",
      background: "none",
    });
    expect(ruleFor(chip, ".chip::before")).toMatchObject({
      position: "absolute",
      inset: "0.3125rem 0", // vertical inset matches vertical padding so the pill hugs the text
      "z-index": "-1",
      "border-radius": "999px",
      background: "var(--bg-raised)",
    });
  });

  it("puts a chip's number and its name on one baseline, the row centred in its hit area", async () => {
    const chip = await stylesheet("ObjChip.module.css");
    // Inline-grid aligns the monospace object ID and object name on a shared baseline while centering the row vertically.
    expect(ruleFor(chip, ".chip")).toMatchObject({
      display: "inline-grid",
      "grid-template-columns": "auto minmax(0, auto)",
      "align-items": "baseline",
      "align-content": "center",
      "justify-content": "center",
    });
    expect(chip).not.toMatch(/align-items: center|align-self|vertical-align: (middle|top|bottom)/);
    expect(ruleFor(chip, ".id")).toMatchObject({ "font-family": "var(--mono)", "font-size": "0.9em" });
    // Chip aligns on the surrounding text baseline.
    expect(ruleFor(chip, ".chip")["vertical-align"]).toBe("baseline");
  });

  // Guide pane uses select dropdowns instead of pill rows so navigation fits narrow screens.
  it("gives the rows of short choices one pill: the search's toggles, an object's section links", async () => {
    const global = await stylesheet("../styles/global.css");
    expect(ruleFor(global, ".button.pill")).toEqual({
      padding: "0.1rem 0.65rem",
      "border-radius": "999px",
      "font-size": "0.8125rem",
    });
    mockServer({ loggedIn: "alice" });
    const { unmount } = render(
      <ObjectBrowser me={{ login: "alice", player: ALICE, name: "Alice" }} onOpenVerb={vi.fn()} />,
    );
    const sections = await screen.findByRole("navigation", { name: "Sections" });
    const toggles = screen.getByRole("group", { name: "Show only" });
    for (const row of [sections, toggles]) {
      const buttons = within(row).getAllByRole("button");
      expect(buttons.map((b) => b.className)).toEqual(buttons.map(() => "button pill"));
    }
    unmount();
    render(<GuidePane />);
    const guides = await screen.findByRole("navigation", { name: "Guides" });
    expect(within(guides).queryAllByRole("button")).toEqual([]);
    expect(within(guides).getAllByRole("combobox").map((list) => list.classList.contains("field"))).toEqual([true]);
  });
});

describe("the header on a phone's width", () => {
  /** Renders the app as `who` in `mode` and waits for WebSocket connection. */
  async function connected(who: "alice" | "merlin", mode: "build" | "play" = "build"): Promise<MockServer> {
    startIn(mode);
    const server = mockServer({ loggedIn: who });
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(/^Connected as /);
    return server;
  }

  it("is one row: its name, the badge and the count left out, the status cut short to its dot", async () => {
    const css = await stylesheet("Workspace.module.css");
    const { inside } = cssMedia(css, "(max-width: 640px)");
    expect(cssRule(inside, ".bar")).toMatchObject({ "flex-wrap": "nowrap", gap: "var(--control-gap)" });
    expect(cssRule(inside, ".brand,\n.badge,\n.quota")).toEqual({ display: "none" });
    expect(cssRule(inside, ".status")).toMatchObject({ "container-type": "inline-size" });
    expect(cssRule(inside, ".account")).toMatchObject({ flex: "none", "max-width": "45%" });
    // Container query hides status text visually while keeping it accessible when space is under 6em.
    expect(css).toMatch(/@container \(max-width: 6em\) \{\s*\.statusText \{\s*position: absolute;/);
    // Pane tabs stay at the top below the header.
    expect(cssRule(css, ".workspace")["flex-direction"]).toBe("column");
  });

  it("says in the account menu, at any width, what the narrow header leaves out: the grant and the quota", async () => {
    await connected("merlin");
    const header = screen.getAllByRole("banner")[0]; // app header banner (distinct from the ObjectBrowser header)
    expect(within(header).getByText("wizard")).toBeDefined(); // badge is rendered in header when viewport is wide
    await userEvent.click(within(header).getByRole("button", { name: /^Merlin \(#\d+\)$/ }));
    const menu = screen.getByRole("group", { name: "Account" });
    expect(within(menu).getByText(/^You are a wizard\. Your quota: \d+ objects, \d+ tasks\.$/)).toBeDefined();
  });

  it("says a player's own quota, with no grant, in theirs", async () => {
    await connected("alice", "play");
    await userEvent.click(within(screen.getAllByRole("banner")[0]).getByRole("button", { name: /^Alice \(#\d+\)$/ }));
    const menu = screen.getByRole("group", { name: "Account" });
    expect(within(menu).getByText(/^Your quota: \d+ of \d+ objects, \d+ of \d+ tasks\.$/)).toBeDefined();
    expect(within(menu).queryByText(/You are a/)).toBeNull();
  });
});
