// Tests responsive column counts in build mode (1/2/3 columns by viewport width or Layout menu choice)
// and the combined side column in 2-column mode.

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { DEFAULT_WIDTHS, LAYOUT_KEY, type Layout } from "../../layout";
import { FIRST_ROOM } from "../../mock/server";
import { atWidth, cssRule, mockServer, startIn, stylesheet, verbNamed } from "../../test/helpers";
import { autoLabel } from "./LayoutMenu";

/** Renders the app in build mode at `width` as `who`, optionally seeding persisted layout state. */
async function building(width: number, who: "alice" | "merlin" = "alice", remembered?: Partial<Layout>) {
  atWidth(width);
  startIn("build");
  if (remembered) localStorage.setItem(LAYOUT_KEY, JSON.stringify(remembered));
  const server = mockServer({ loggedIn: who });
  render(<App />);
  await within((await screen.findAllByRole("banner"))[0]).findByText("Connected");
  return server;
}

/** Returns visible pane section labels in DOM order. */
const panes = () =>
  screen
    .getAllByRole("region")
    .filter((r) => r.tagName === "SECTION" && r.id.startsWith("pane-"))
    .map((r) => r.getAttribute("aria-label"));
const grid = () => document.querySelector<HTMLElement>("[data-columns]")!;
const workspace = () => document.querySelector<HTMLElement>("[data-mode]")!;
const tabsOf = (name: string) =>
  within(screen.getByRole("tablist", { name }))
    .getAllByRole("tab")
    .map((t) => [t.textContent, t.getAttribute("aria-selected") === "true"]);
const stored = (): Layout | null => JSON.parse(localStorage.getItem(LAYOUT_KEY) ?? "null");

async function openMenu() {
  const button = screen.getByRole("button", { name: "Layout" });
  if (button.getAttribute("aria-expanded") !== "true") await userEvent.click(button);
  return screen.getByRole("group", { name: "Layout" });
}

/** Selects a column count radio option (Auto, 1, 2, or 3) in the Layout menu. */
async function chooseColumns(name: string) {
  const menu = await openMenu();
  await userEvent.click(within(within(menu).getByRole("group", { name: "Columns" })).getByRole("radio", { name }));
}

describe("Workspace, in two columns below 1280px", () => {
  it.each([1024, 1180])("at %ipx: the console on the left, and a side column with every other pane's tab", async (w) => {
    await building(w);
    expect(workspace().dataset.count).toBe("2");
    expect(panes()).toEqual(["Objects", "Console"]); // DOM order; CSS reorders Console to the left in paired mode
    expect(grid().dataset.columns).toBe("centre side");
    expect(grid().hasAttribute("data-paired")).toBe(true);
    expect(grid().style.getPropertyValue("--columns")).toBe("minmax(16rem, 1fr) minmax(24rem, 1.15fr)");
    expect(tabsOf("Side column")).toEqual([
      ["Objects", true],
      ["Guide", false],
      ["Editor", false],
      ["Tasks", false],
    ]);
    expect(screen.queryByRole("tablist", { name: "Objects pane" })).toBeNull();
    expect(screen.queryByRole("tablist", { name: "Editor pane" })).toBeNull();
    expect(await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` })).toBeDefined();
    // CSS places Console first and moves the divider border to the side column's left edge.
    const css = await stylesheet("Workspace.module.css");
    expect(cssRule(css, ".panes[data-paired] .console")).toEqual({ order: "-1" });
    expect(cssRule(css, ".panes[data-paired] .left")).toEqual({ "border-right": "0", "border-left": "1px solid var(--rule)" });
  });

  it("shows the tab chosen in the side column, and remembers it, the next time too", async () => {
    await building(1024);
    await userEvent.click(within(screen.getByRole("tablist", { name: "Side column" })).getByRole("tab", { name: "Tasks" }));
    expect(panes()).toEqual(["Console", "Tasks"]); // editor column now acts as the side column with the same combined tabs
    expect(tabsOf("Side column").find(([, selected]) => selected)).toEqual(["Tasks", true]);
    expect(await screen.findByText("2 of 3 tasks")).toBeDefined();
    expect(stored()?.side).toBe("tasks");

    cleanup();
    render(<App />);
    await within((await screen.findAllByRole("banner"))[0]).findByText("Connected");
    expect(panes()).toEqual(["Console", "Tasks"]);
    expect(tabsOf("Side column").find(([, selected]) => selected)).toEqual(["Tasks", true]);

    // Expanding back to 3 columns retains the last active right-column tab.
    cleanup();
    atWidth(1366);
    render(<App />);
    await within((await screen.findAllByRole("banner"))[0]).findByText("Connected");
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
    expect(tabsOf("Editor pane")).toEqual([
      ["Editor", false],
      ["Tasks", true],
    ]);
  });

  it("goes to the editor's tab to open a verb, and to the Guide's from the Layout menu", async () => {
    await building(1180, "merlin");
    const verbs = await screen.findByRole("region", { name: "Verbs" });
    await userEvent.click(within(verbs).getByRole("button", { name: verbNamed("fumble") }));
    expect(await screen.findByRole("textbox", { name: `Source of #${FIRST_ROOM}.fumble` })).toBeDefined();
    expect(panes()).toEqual(["Console", "Editor"]);
    expect(tabsOf("Side column")).toEqual([
      ["Objects", false],
      ["Guide", false],
      ["Editor", true],
      ["Tasks", false],
      ["Admin", false],
    ]);
    // Toggling a pane back on from the Layout menu selects it in the side column.
    await userEvent.click(within(await openMenu()).getByRole("checkbox", { name: "Guide" }));
    await userEvent.click(within(await openMenu()).getByRole("checkbox", { name: "Guide" }));
    expect(panes()).toEqual(["Guide", "Console"]);
    expect(await screen.findByRole("article", { name: "The guides" })).toBeDefined();
  });

  it("resizes the side column by its edge, beside the console, as the right column's width", async () => {
    await building(1024);
    const edges = screen.getAllByRole("separator");
    expect(edges.map((e) => e.getAttribute("aria-label"))).toEqual(["Resize the side column"]);
    expect(edges[0].dataset.side).toBe("left"); // resize handle sits on the side column's left edge, beside Console
    fireEvent.keyDown(edges[0], { key: "ArrowLeft" }); // widen side column
    expect(stored()?.right).toBe(DEFAULT_WIDTHS.right + 16);
    expect(grid().style.getPropertyValue("--columns")).toBe(`minmax(16rem, 1fr) ${DEFAULT_WIDTHS.right + 16}px`);
    // Same resize handle applies regardless of which tab is active in the side column.
    await userEvent.click(within(screen.getByRole("tablist", { name: "Side column" })).getByRole("tab", { name: "Tasks" }));
    expect(screen.getAllByRole("separator").map((e) => e.getAttribute("aria-label"))).toEqual(["Resize the side column"]);
    expect(document.getElementById("pane-editor")!.contains(screen.getByRole("separator"))).toBe(true);
  });

  it("is the side column alone, with no edge, with the console hidden", async () => {
    await building(1024, "alice", { shown: { console: false } as Layout["shown"] });
    expect(panes()).toEqual(["Objects"]);
    expect(grid().dataset.columns).toBe("side");
    expect(grid().style.getPropertyValue("--columns")).toBe("minmax(0, 1fr)");
    expect(screen.queryAllByRole("separator")).toEqual([]);
  });
});

describe("Workspace, by the window's width, and as the Layout menu's Columns chooses", () => {
  it("is in three columns at 1366px, and one pane at a time at 1000px", async () => {
    await building(1366);
    expect(workspace().dataset.count).toBe("3");
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
    expect(screen.queryByRole("tablist", { name: "Side column" })).toBeNull();
    cleanup();
    await building(1000);
    expect(workspace().dataset.count).toBe("1");
    expect(screen.getByRole("tablist", { name: "Panes" }).hidden).toBe(false);
  });

  it("offers Auto, 1, 2 and 3, says what Auto makes at this width, and remembers the choice", async () => {
    await building(1024);
    const columns = within(await openMenu()).getByRole("group", { name: "Columns" });
    expect(
      within(columns)
        .getAllByRole("radio")
        .map((r) => [r.parentElement?.textContent, (r as HTMLInputElement).checked]),
    ).toEqual([
      ["Auto", true],
      ["1", false],
      ["2", false],
      ["3", false],
    ]);
    expect(within(columns).getByRole("radio", { name: "Auto", description: `Auto: ${autoLabel(2)}` })).toBeDefined();

    await chooseColumns("3");
    expect(stored()?.columns).toBe(3);
    expect(workspace().dataset.count).toBe("3");
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
    cleanup();
    render(<App />);
    await within((await screen.findAllByRole("banner"))[0]).findByText("Connected");
    expect(panes()).toEqual(["Objects", "Console", "Editor"]); // persisted 3-column override holds even at 1024px

    await chooseColumns("Auto");
    expect(stored()?.columns).toBe("auto");
    expect(panes()).toEqual(["Objects", "Console"]);
  });

  it("is one pane at a time with 1, on a wide screen too, with the phone's tabs and no edges", async () => {
    await building(1366);
    await chooseColumns("1");
    expect(workspace().dataset.count).toBe("1");
    const tabs = screen.getByRole("tablist", { name: "Panes" });
    expect(tabs.hidden).toBe(false);
    expect(within(tabs).getAllByRole("tab").map((t) => t.textContent)).toEqual(["Objects", "Console", "Editor"]);
    expect(screen.queryAllByRole("separator")).toEqual([]);
    const css = await stylesheet("Workspace.module.css");
    expect(cssRule(css, '.workspace[data-count="1"] .pane[data-active="false"]')).toEqual({ display: "none" });
    expect(cssRule(css, '.workspace[data-count="1"] .tabs')).toMatchObject({ display: "flex" });
    await userEvent.click(within(tabs).getByRole("tab", { name: "Editor" }));
    expect(document.getElementById("pane-editor")!.dataset.active).toBe("true");
  });

  it("is two columns with 2 on a wide screen, and three with 3 on a narrow one", async () => {
    await building(1600);
    await chooseColumns("2");
    expect(panes()).toEqual(["Objects", "Console"]);
    expect(screen.getByRole("tablist", { name: "Side column" })).toBeDefined();
    cleanup();
    await building(900, "alice", { columns: 3 });
    expect(workspace().dataset.count).toBe("3");
    expect(panes()).toEqual(["Objects", "Console", "Editor"]);
    await waitFor(() => expect(screen.getAllByRole("separator")).toHaveLength(2));
  });
});
