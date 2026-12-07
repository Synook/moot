// CSS and DOM contract tests for on-screen keyboard layout flags (`data-keyboard="open"` and `data-short`,
// set by viewport.ts). Verifies that short viewports hide non-essential chrome without animations,
// inputs keep `KEYBOARD_MARGIN` scroll clearance, touch-action blocks unintended page panning,
// and bottom safe-area padding (`--home-bar`) clears the home indicator only while the keyboard is closed.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../../App";
import { atWidth, cssRule, cssRules, mockServer, moduleSelector, startIn, stylesheets } from "../../test/helpers";
import { KEYBOARD_MARGIN } from "../../viewport";
import consoleStyles from "../console/Console.module.css";
import browserStyles from "../objects/ObjectBrowser.module.css";
import styles from "./Workspace.module.css";

const OPEN = ':global(:root[data-keyboard="open"][data-short])';
/** Matches when the on-screen keyboard is open regardless of viewport height. */
const KEYBOARD = ':global(:root[data-keyboard="open"])';

/** Prefixes CSS module selectors with the open-keyboard + short-viewport selector. */
const open = (...selectors: string[]) => selectors.map((s) => `${OPEN} ${s}`).join(",\n");

/** Workspace selectors hidden (or padded for the status bar) when the keyboard makes the viewport short. */
const HIDES = open(".bar:not(:focus-within)", ".terms", ".workspace .tabs", ".paneTabs");
const CLEARS = open(".bar:not(:focus-within) ~ .panes");
/** ObjectBrowser header selector that switches from sticky to static while short with keyboard open. */
const SCROLLS = open(".objectHead");
/** Editor header metadata line hidden while short with keyboard open. */
const META = open(".head > .meta");
/** VerbEditor schedule section hidden while short with keyboard open. */
const SCHEDULE = open(".schedule");
/** VerbEditor keyboard-shortcut hint hidden whenever the on-screen keyboard is open. */
const HINT = `${KEYBOARD} .hint`;
/** Form controls given bottom scroll margin (`KEYBOARD_MARGIN`) while the on-screen keyboard is open. */
const FIELDS = ["input", "textarea", "select", "[contenteditable]"]
  .map((field) => `:root[data-keyboard="open"] ${field}`)
  .join(",\n");

/**
 * Elements with restricted `touch-action` while the keyboard is open (`[file, selector, touch-action]`):
 * non-scrolling fixed layers allow pinch-zoom only, and horizontal strips allow `pan-x pinch-zoom`.
 */
const PANS = [
  ["components/auth/DeleteAccount.module.css", `${KEYBOARD} .backdrop`, "pinch-zoom"],
  ["components/console/Console.module.css", `${KEYBOARD} .exitsRow`, "pan-x pinch-zoom"],
  ["components/workspace/Workspace.module.css", `${KEYBOARD} .workspace`, "pinch-zoom"],
  ["components/workspace/Workspace.module.css", `${KEYBOARD} .paneTabs`, "pan-x pinch-zoom"],
] as const;

/** CSS custom property defined on Workspace for the bottom home-indicator safe area inset. */
const HOME_BAR = "--home-bar";

/**
 * Bottom-reaching containers (`[file, selector]`) whose bottom padding includes `--home-bar`:
 * console prompt/composer, pane scrollers, guide search results, and the account-deletion backdrop.
 */
const FEET = [
  ["components/admin/AdminPane.module.css", ".pane"],
  ["components/console/Console.module.css", ".prompt"],
  ["components/auth/DeleteAccount.module.css", ".backdrop"],
  ["components/guide/GuidePane.module.css", ".scroller"],
  ["components/guide/GuidePane.module.css", ".results"],
  ["components/console/Letters.module.css", ".writing"],
  ["components/objects/ObjectBrowser.module.css", ".view"],
  ["components/tasks/TasksPane.module.css", ".tasks"],
  ["components/editor/VerbEditor.module.css", ".editor"],
] as const;

/**
 * Scrollable boxes that do not reach the viewport bottom (`[file, selector]`) and therefore
 * omit `--home-bar` padding (transcript, popovers, dropdowns, diagnostics, JSON fields).
 */
const ABOVE_THE_FOOT = [
  ["components/objects/CollectionEditor.module.css", ".json"],
  ["components/console/Console.module.css", ".output"],
  ["components/console/Console.module.css", ".popup"],
  ["components/objects/Fields.module.css", ".found"],
  ["components/objects/ObjectBrowser.module.css", ".popover"],
  ["components/objects/Parts.module.css", ".menu"],
  ["components/objects/ValueEditor.module.css", ".editor textarea.json"],
  ["components/editor/VerbEditor.module.css", ".diagnostics"],
] as const;

/** Strips CSS comments and `@media` blocks to return unconditional top-level rules. */
function outsideMedia(css: string): string {
  let bare = css.replace(/\/\*[\s\S]*?\*\//g, "");
  for (let at = bare.indexOf("@media"); at >= 0; at = bare.indexOf("@media")) {
    let depth = 0;
    let end = bare.indexOf("{", at);
    for (; end < bare.length; end++) {
      if (bare[end] === "{") depth++;
      else if (bare[end] === "}" && --depth === 0) break;
    }
    bare = bare.slice(0, at) + bare.slice(end + 1);
  }
  return bare;
}

/** Resolves effective `padding-bottom` from either `padding-bottom` or shorthand `padding`. */
function paddingBottom(declarations: Record<string, string>): string | undefined {
  if (declarations["padding-bottom"] !== undefined) return declarations["padding-bottom"];
  if (declarations.padding === undefined) return undefined;
  const values = [""]; // split on spaces outside parentheses
  let depth = 0;
  for (const c of declarations.padding) {
    if (c === " " && depth === 0) values.push("");
    else {
      if (c === "(") depth++;
      else if (c === ")") depth--;
      values[values.length - 1] += c;
    }
  }
  return values[values.length < 3 ? 0 : 2];
}

/** Collects all CSS rules targeting `[data-keyboard="open"]` (excluding `:not(...)`) across stylesheets. */
async function rulesUnderTheFlag() {
  const sheets = await stylesheets();
  return Object.entries(sheets).flatMap(([file, css]) =>
    cssRules(css)
      .filter((r) => r.selector.replaceAll(':not([data-keyboard="open"])', "").includes('[data-keyboard="open"]'))
      .map((r) => [file, r.selector, r.declarations] as const),
  );
}

/** Subset of keyboard rules that also require `[data-short]` (collapsible chrome). */
async function chromeRules() {
  return (await rulesUnderTheFlag()).filter(([, selector]) => selector.includes("[data-short]"));
}

describe("the chrome while an on-screen keyboard is up, in the stylesheets", () => {
  it("hides the header, the banner, the column tabs and the panes' tabs, under both flags, at any width", async () => {
    const sheets = await stylesheets();
    const workspace = sheets["components/workspace/Workspace.module.css"];
    expect(cssRule(workspace, HIDES)).toEqual({ display: "none" });
    expect(cssRule(workspace, CLEARS)).toEqual({ "padding-top": "env(safe-area-inset-top, 0px)" });
    const browser = sheets["components/objects/ObjectBrowser.module.css"];
    expect(cssRule(browser, SCROLLS)).toEqual({ position: "static" }); // switches from sticky to static while short with keyboard open
    expect(cssRule(browser, ".objectHead").position).toBe("sticky");

    // Verify the exact set of `data-keyboard` rules across all stylesheets, all outside `@media` queries.
    const under = await rulesUnderTheFlag();
    expect(under.map(([file, selector]) => [file, selector])).toEqual([
      ["components/auth/DeleteAccount.module.css", PANS[0][1]],
      ["components/console/Console.module.css", PANS[1][1]],
      ["components/editor/ScheduleControl.module.css", SCHEDULE],
      ["components/editor/VerbEditor.module.css", META],
      ["components/editor/VerbEditor.module.css", HINT],
      ["components/objects/ObjectBrowser.module.css", SCROLLS],
      ["components/workspace/Workspace.module.css", PANS[2][1]],
      ["components/workspace/Workspace.module.css", PANS[3][1]],
      ["components/workspace/Workspace.module.css", HIDES],
      ["components/workspace/Workspace.module.css", CLEARS],
      ["styles/global.css", FIELDS],
    ]);
    for (const [file, selector] of under) expect(outsideMedia(sheets[file])).toContain(`\n${selector} {`);
    for (const [, selector] of await chromeRules()) {
      for (const one of selector.split(",\n")) expect(one.startsWith(`${OPEN} `)).toBe(true);
    }
    // Rules requiring `data-keyboard` alone (without `data-short`) leave chrome intact for tall tablets,
    // adjusting only touch-action, shortcut hints, input scroll margin, and `--home-bar`.
    const alone = under.filter(([, selector]) => !selector.includes("[data-short]"));
    const pans = PANS.map(([file, selector, value]) => [
      file,
      selector,
      { "touch-action": value, ...(selector === `${KEYBOARD} .workspace` && { [HOME_BAR]: "0px" }) },
    ]);
    expect(alone.map(([file, selector, declarations]) => [file, selector, declarations])).toEqual([
      ...pans.slice(0, 2),
      ["components/editor/VerbEditor.module.css", HINT, { display: "none" }],
      ...pans.slice(2),
      ["styles/global.css", FIELDS, { "scroll-margin-bottom": `${KEYBOARD_MARGIN}px` }],
    ]);
  });

  // With `scroll-margin-bottom: KEYBOARD_MARGIN`, focusing a field keeps it above WebKit's threshold
  // so iOS does not pan the whole page.
  it("gives what is typed in KEYBOARD_MARGIN of room below it, under the keyboard's flag alone", async () => {
    expect(KEYBOARD_MARGIN).toBe(50); // matches WebKit's minimumDistanceFromKeyboardToTriggerScroll
    const sheets = await stylesheets();
    const global = sheets["styles/global.css"];
    expect(cssRule(global, FIELDS)).toEqual({ "scroll-margin-bottom": `${KEYBOARD_MARGIN}px` });
    expect(outsideMedia(global)).toContain(`\n${FIELDS} {`); // unconditional (no media query)
    // Ensure no other stylesheet sets scroll-margin rules.
    const margins = Object.entries(sheets).flatMap(([file, css]) =>
      cssRules(css)
        .filter((r) => Object.keys(r.declarations).some((property) => property.startsWith("scroll-margin")))
        .map((r) => [file, r.selector]),
    );
    expect(margins).toEqual([["styles/global.css", FIELDS]]);
  });

  it("hides the verb editor's hint of its shortcuts with the keyboard's flag alone, at any width", async () => {
    const css = (await stylesheets())["components/editor/VerbEditor.module.css"];
    expect(cssRule(css, HINT)).toEqual({ display: "none" });
    expect(cssRule(css, ".hint").display).toBeUndefined(); // visible by default
    expect(outsideMedia(css)).toContain(`\n${HINT} {`); // outside any media query
    const under = cssRules(css).filter((r) => r.selector.includes("data-keyboard"));
    expect(under.map((r) => r.selector)).toEqual([META, HINT]);
  });

  it("hides the editors' line of owner and perms under both flags, at any width", async () => {
    const css = (await stylesheets())["components/editor/VerbEditor.module.css"];
    expect(cssRule(css, META)).toEqual({ display: "none" });
    expect(cssRule(css, ".meta").display).toBeUndefined(); // visible by default
    expect(outsideMedia(css)).toContain(`\n${META} {`); // outside any media query
  });

  it("hides the verb editor's schedule under both flags, at any width", async () => {
    const css = (await stylesheets())["components/editor/ScheduleControl.module.css"];
    expect(cssRule(css, SCHEDULE)).toEqual({ display: "none" });
    const own = cssRules(css).find((r) => r.selector === ".schedule")!; // base .schedule rule
    expect(own.declarations.display).toBe("grid"); // visible by default
    expect(outsideMedia(css)).toContain(`\n${SCHEDULE} {`); // outside any media query
    expect(cssRules(css).filter((r) => r.selector.includes("data-keyboard")).map((r) => r.selector)).toEqual([
      SCHEDULE,
    ]);
  });

  it("refuses a finger's pan where nothing scrolls while the keyboard is up alone, and lets a pinch zoom", async () => {
    const sheets = await stylesheets();
    const rule = (file: string, selector: string) => {
      const match = Object.entries(sheets).find(([k]) => k.endsWith(`/${file}`));
      if (!match) throw new Error(`stylesheet not found: ${file}`);
      return cssRule(match[1], selector);
    };
    // Base rules omit touch-action so single-finger panning works normally when zoomed in without a keyboard.
    for (const [file, selector] of [
      ["Workspace.module.css", ".workspace"],
      ["DeleteAccount.module.css", ".backdrop"],
      ["Workspace.module.css", ".paneTabs"],
      ["Console.module.css", ".exitsRow"],
    ]) {
      expect(rule(file, selector)["touch-action"], selector).toBeUndefined();
    }
    // Scrollable overlays and horizontal strips contain their own overscroll.
    expect(rule("DeleteAccount.module.css", ".dialog")).toMatchObject({
      "overflow-y": "auto",
      "overscroll-behavior": "contain",
    });
    for (const [file, selector] of [
      ["Workspace.module.css", ".paneTabs"],
      ["Console.module.css", ".exitsRow"],
    ]) {
      expect(rule(file, selector)).toMatchObject({ "overflow-x": "auto", "overscroll-behavior-x": "contain" });
    }
    // Login page scrolls vertically; contain overscroll without blocking touch scrolling.
    expect(rule("Login.module.css", ".welcome")).toMatchObject({
      "overflow-y": "auto",
      "overscroll-behavior": "contain",
    });
    // Only keyboard pan-guards and draggable resize handles define `touch-action`.
    const touchActions = Object.entries(sheets).flatMap(([file, css]) =>
      cssRules(css)
        .filter((r) => r.declarations["touch-action"] !== undefined)
        .map((r) => [file, r.selector, r.declarations["touch-action"]]),
    );
    expect(touchActions).toEqual([
      PANS[0],
      PANS[1],
      ["components/workspace/LayoutMenu.module.css", ".resizer", "none"],
      ["components/workspace/LayoutMenu.module.css", ".grip", "none"],
      PANS[2],
      PANS[3],
    ]);
  });

  it("hides nothing of the console's: its exits and its command line stay", async () => {
    const under = await chromeRules();
    expect(under.filter(([file]) => file === "components/console/Console.module.css")).toEqual([]);
    // Verify no console or pane content is hidden, and only approved selectors use `display: none`.
    for (const [, selector, declarations] of under) {
      expect(selector).not.toMatch(/\.(console|pane|panel|prompt|exitsRow|dock)\b/);
      if (declarations.display !== undefined) expect([HIDES, META, SCHEDULE]).toContain(selector);
    }
    // Console prompt includes `--home-bar` padding, which collapses to 0px while the keyboard is open.
    const css = (await stylesheets())["components/console/Console.module.css"];
    expect(paddingBottom(cssRule(css, ".prompt"))).toBe(`calc(0.5rem + var(${HOME_BAR}, 0px))`);
    expect(cssRules(css).filter((r) => r.selector.includes(".prompt") && r.selector.includes("data-keyboard"))).toEqual(
      [],
    );
  });

  it("animates nothing as the flag comes and goes: no transition, and no animation", async () => {
    const sheets = await stylesheets();
    for (const file of [
      "components/workspace/Workspace.module.css",
      "components/objects/ObjectBrowser.module.css",
      "components/editor/VerbEditor.module.css",
    ]) {
      expect(sheets[file].replace(/\/\*[\s\S]*?\*\//g, "")).not.toMatch(/\b(transition|animation)\b/);
    }
  });
});

// Tests for bottom home-indicator safe-area padding (`--home-bar`): defined once on Workspace,
// zeroed while the keyboard covers the home bar, and applied to bottom-reaching containers.
describe("the room for a phone's home bar, at the app's foot", () => {
  it("is defined once, on the workspace, and is none while the keyboard is up", async () => {
    const sheets = await stylesheets();
    const workspace = sheets["components/workspace/Workspace.module.css"];
    expect(cssRule(workspace, ".workspace")[HOME_BAR]).toBe("env(safe-area-inset-bottom, 0px)");
    expect(cssRule(workspace, `${KEYBOARD} .workspace`)[HOME_BAR]).toBe("0px");
    expect(outsideMedia(workspace)).toContain(`\n${KEYBOARD} .workspace {`); // outside media queries so it applies at any viewport width
    // Ensure `--home-bar` is defined nowhere else.
    const defining = Object.entries(sheets).flatMap(([file, css]) =>
      cssRules(css)
        .filter((r) => r.declarations[HOME_BAR] !== undefined)
        .map((r) => [file, r.selector, r.declarations[HOME_BAR]]),
    );
    expect(defining).toEqual([
      ["components/workspace/Workspace.module.css", ".workspace", "env(safe-area-inset-bottom, 0px)"],
      ["components/workspace/Workspace.module.css", `${KEYBOARD} .workspace`, "0px"],
    ]);
    for (const [file, css] of Object.entries(sheets)) {
      if (file !== "components/workspace/Workspace.module.css") expect(css, file).not.toMatch(/--home-bar\s*:/);
    }
  });

  it("is kept under the command line and at the foot of every pane's scroll box, in its padding there", async () => {
    const sheets = await stylesheets();
    for (const [file, selector] of FEET) {
      expect(paddingBottom(cssRule(sheets[file], selector)), `${file} ${selector}`).toMatch(
        /^calc\(\S+ \+ var\(--home-bar, 0px\)\)$/,
      );
    }
    // Account-deletion dialog max-height also reserves room for `--home-bar`.
    const dialog = cssRule(sheets["components/auth/DeleteAccount.module.css"], ".dialog");
    expect(dialog["max-height"]).toBe(`calc(var(--app-height, 100dvh) - 2 * var(--gutter) - var(${HOME_BAR}, 0px))`);
    // Every scrollable container must either include `--home-bar`, be listed in ABOVE_THE_FOOT,
    // or be the standalone login page (which adds safe-area-inset-bottom directly).
    const scrolling = Object.entries(sheets).flatMap(([file, css]) =>
      cssRules(css)
        .filter((r) => r.declarations["overflow-y"] === "auto" || r.declarations.overflow === "auto")
        .map((r) => `${file} ${r.selector}`),
    );
    const scrollers = FEET.filter(([, selector]) => ![".prompt", ".writing", ".backdrop"].includes(selector));
    expect(scrolling.sort()).toEqual(
      [
        ...[...scrollers, ...ABOVE_THE_FOOT].map(([file, selector]) => `${file} ${selector}`),
        "components/auth/DeleteAccount.module.css .dialog",
        "components/auth/Login.module.css .welcome",
      ].sort(),
    );
    expect(cssRule(sheets["components/auth/Login.module.css"], ".welcome")["padding-bottom"]).toBe(
      "calc(2rem + env(safe-area-inset-bottom, 0px))",
    );
  });
});

describe("the chrome while an on-screen keyboard is up, in the page", () => {
  afterEach(() => {
    delete document.documentElement.dataset.keyboard;
    delete document.documentElement.dataset.short;
  });

  /** Toggles `data-keyboard` and `data-short` attributes on `<html>`. */
  const flags = (keyboard: boolean, short: boolean) => {
    const root = document.documentElement;
    if (keyboard) root.dataset.keyboard = "open";
    else delete root.dataset.keyboard;
    if (short) root.dataset.short = "";
    else delete root.dataset.short;
  };

  let queries = 0;
  /**
   * Returns elements matching a CSS-module selector in the rendered DOM (jsdom does not apply CSS).
   * Appends a unique `:not([data-query=...])` predicate to bypass jsdom's selector cache for `:focus-within`.
   */
  const picked = (selector: string, classes: Record<string, string>) => {
    const fresh = `:not([data-query="${++queries}"])`;
    const each = moduleSelector(selector, classes).split(",\n");
    return [...document.querySelectorAll<HTMLElement>(each.map((s) => s + fresh).join(", "))];
  };

  /** Renders the app in build mode as Alice at `width` with a terms banner and optional `roomEvents`. */
  async function building(width = 390, roomEvents = false) {
    atWidth(width);
    startIn("build");
    const server = mockServer({ loggedIn: "alice", roomEvents });
    server.termsGate = false; // show as a top banner rather than a console gate
    server.terms = "Be kind.";
    render(<App />);
    await within((await screen.findAllByRole("banner"))[0]).findByText("Connected");
    await screen.findByRole("article", { name: /^The First Room/ });
    return server;
  }

  it("has the header, the banner, the column tabs and the panes' tabs picked out, and the view's header", async () => {
    await building();
    const header = screen.getAllByRole("banner")[0];
    const banner = await screen.findByRole("region", { name: "The terms" });
    const columnTabs = screen.getByRole("tablist", { name: "Panes" });
    const objectsTabs = screen.getByRole("tablist", { name: "Objects pane" });
    const editorTabs = screen.getByRole("tablist", { name: "Editor pane" });
    const panes = document.querySelector<HTMLElement>("[data-columns]")!;
    const view = screen.getByRole("article", { name: /^The First Room/ });
    const viewHead = view.querySelector("header")!;
    // Single-pane mode at narrow width.
    expect(document.querySelector<HTMLElement>("[data-mode]")?.dataset.count).toBe("1");

    // Chrome stays visible unless both flags are set.
    for (const [keyboard, short] of [
      [false, false],
      [true, false],
      [false, true],
    ]) {
      flags(keyboard, short);
      expect(picked(HIDES, styles)).toEqual([]);
      expect(picked(CLEARS, styles)).toEqual([]);
      expect(picked(SCROLLS, browserStyles)).toEqual([]);
    }

    // Both flags set: chrome selectors match.
    flags(true, true);
    expect(picked(HIDES, styles)).toEqual([header, banner, columnTabs, objectsTabs, editorTabs]);
    expect([header.className, banner.className, columnTabs.className]).toEqual([styles.bar, styles.terms, styles.tabs]);
    expect([objectsTabs.className, editorTabs.className]).toEqual([styles.paneTabs, styles.paneTabs]);
    expect(picked(CLEARS, styles)).toEqual([panes]);
    expect(picked(SCROLLS, browserStyles)).toEqual([viewHead]);
    // Console, editor, and object browser content remain outside the hidden elements.
    const hidden = picked(HIDES, styles);
    for (const kept of [
      screen.getByRole("textbox", { name: "Command" }),
      document.getElementById("pane-console")!,
      document.getElementById("panel-verb")!,
      document.getElementById("panel-objects")!,
      screen.getByRole("combobox", { name: "Search objects" }),
    ]) {
      expect(hidden.some((el) => el.contains(kept))).toBe(false);
    }

    // Closing the keyboard restores chrome immediately.
    flags(false, true);
    expect(picked(HIDES, styles)).toEqual([]);
    expect(picked(SCROLLS, browserStyles)).toEqual([]);
  });

  it("has them picked out at a wide width too, in two columns, under both flags and not the flag alone", async () => {
    // Landscape iPad (1194px): two-column paired mode with combined side-column tabs.
    await building(1194);
    const panes = document.querySelector<HTMLElement>("[data-columns]")!;
    expect(panes.dataset.paired).toBeDefined();
    const header = screen.getAllByRole("banner")[0];
    const banner = await screen.findByRole("region", { name: "The terms" });
    const columnTabs = screen.getByRole("tablist", { name: "Panes" }); // present in DOM even when hidden at this width
    const sideTabs = screen.getByRole("tablist", { name: "Side column" });
    const viewHead = screen.getByRole("article", { name: /^The First Room/ }).querySelector("header")!;
    flags(true, false); // keyboard open on a tall viewport leaves chrome visible
    expect([picked(HIDES, styles), picked(CLEARS, styles), picked(SCROLLS, browserStyles)]).toEqual([[], [], []]);
    flags(true, true);
    expect(picked(HIDES, styles)).toEqual([header, banner, columnTabs, sideTabs]);
    expect(picked(CLEARS, styles)).toEqual([panes]);
    expect(picked(SCROLLS, browserStyles)).toEqual([viewHead]);
    const hidden = picked(HIDES, styles);
    for (const kept of [
      screen.getByRole("textbox", { name: "Command" }),
      document.getElementById("pane-console")!,
      document.getElementById("pane-objects")!,
      screen.getByRole("combobox", { name: "Search objects" }),
    ]) {
      expect(hidden.some((el) => el.contains(kept))).toBe(false);
    }
  });

  it("has every column's tabs picked out in three columns, under both flags", async () => {
    await building(1440);
    expect(document.querySelector<HTMLElement>("[data-columns]")?.dataset.columns).toBe("left centre right");
    const objectsTabs = screen.getByRole("tablist", { name: "Objects pane" });
    const editorTabs = screen.getByRole("tablist", { name: "Editor pane" });
    flags(true, false);
    expect(picked(HIDES, styles)).toEqual([]);
    flags(true, true);
    expect(picked(HIDES, styles)).toEqual([
      screen.getAllByRole("banner")[0],
      await screen.findByRole("region", { name: "The terms" }),
      screen.getByRole("tablist", { name: "Panes" }),
      objectsTabs,
      editorTabs,
    ]);
  });

  // Verify touch-action pan guards match under `data-keyboard="open"` alone at both narrow and tablet widths.
  for (const width of [390, 1194]) {
    it(`has a finger's pan refused with the keyboard's flag, and not without it, ${width} wide`, async () => {
      await building(width, true);
      await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "look{Enter}");
      const exits = await screen.findByRole("navigation", { name: "Exits" });
      const workspace = document.querySelector<HTMLElement>("[data-mode]")!;
      const paneTabs = screen.getAllByRole("tablist").filter((tabs) => tabs.className === styles.paneTabs);
      expect(paneTabs.length).toBe(width === 390 ? 2 : 1); // objects + editor tabs in 1-column mode, or combined side-column tabs in 2-column mode
      const refused = () => [
        picked(PANS[2][1], styles),
        picked(PANS[3][1], styles),
        picked(PANS[1][1], consoleStyles),
      ];
      flags(false, false);
      expect(refused()).toEqual([[], [], []]);
      flags(false, true); // short viewport without keyboard
      expect(refused()).toEqual([[], [], []]);
      for (const short of [false, true]) {
        flags(true, short); // keyboard open regardless of height
        expect(refused()).toEqual([[workspace], paneTabs, [exits]]);
      }
      flags(false, false); // keyboard closed
      expect(refused()).toEqual([[], [], []]);
    });
  }

  it("has what is typed in picked out for its room below it with the keyboard's flag, short or not", async () => {
    await building(1194);
    const typedIn = [
      screen.getByRole("textbox", { name: "Command" }),
      screen.getByRole("combobox", { name: "Search objects" }),
    ];
    for (const short of [false, true]) {
      flags(false, short);
      expect(picked(FIELDS, {})).toEqual([]);
      flags(true, short);
      expect(picked(FIELDS, {})).toEqual(expect.arrayContaining(typedIn));
    }
  });

  it("keeps the header while its menus have the focus, a field typed in there", async () => {
    await building();
    const header = screen.getAllByRole("banner")[0];
    await userEvent.click(within(header).getByRole("button", { name: /^Alice \(#\d+\)$/ }));
    const menu = screen.getByRole("group", { name: "Account" });
    await userEvent.click(within(menu).getByRole("button", { name: "Change password" }));
    const current = within(menu).getByLabelText("Current password");
    expect(document.activeElement).toBe(current);
    flags(true, true); // keyboard open while focusing a password input inside the header menu
    const hidden = picked(HIDES, styles);
    expect(hidden).not.toContain(header);
    expect(hidden).toContain(screen.getByRole("tablist", { name: "Panes" })); // pane tabs still hide
    expect(picked(CLEARS, styles)).toEqual([]); // header itself handles top safe-area inset while visible
    // Moving focus out of the header allows it to hide.
    screen.getByRole("textbox", { name: "Command" }).focus();
    expect(picked(HIDES, styles)).toContain(header);
  });
});
