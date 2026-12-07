// Tests for property table action alignment, inheritance chips, and the inherited-properties fold.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { ALICE, FIRST_ROOM, MERLIN, ROCK, ROOT, THING } from "../../mock/server";
import type { Me, Value } from "../../moot";
import { cssRule, mockServer, stylesheet, unfoldInherited } from "../../test/helpers";
import { ObjectBrowser } from "./ObjectBrowser";
import styles from "./ObjectBrowser.module.css";

const alice: Me = { login: "alice", player: ALICE, name: "Alice" };

/** Raw CSS of `ObjectBrowser.module.css` (jsdom tests do not load CSS modules). */
let css = "";
beforeAll(async () => {
  const fs = "node:fs"; // Available in Vitest's Node runner, omitted from browser app types.
  const { readFileSync } = (await import(/* @vite-ignore */ fs)) as {
    readFileSync: (path: string, encoding: "utf8") => string;
  };
  const here = (import.meta as unknown as { dirname: string }).dirname;
  css = readFileSync(`${here}/ObjectBrowser.module.css`, "utf8");
});

/** Extracts CSS declarations from the first rule matching exact `selector`. */
function rule(selector: string): Record<string, string> {
  const at = css.indexOf(`\n${selector} {`);
  if (at < 0) throw new Error(`no rule for ${selector}`);
  const body = css.slice(css.indexOf("{", at) + 1, css.indexOf("}", at));
  return Object.fromEntries(
    body
      .split(";")
      .map((d) => d.trim())
      .filter(Boolean)
      .map((d) => [d.slice(0, d.indexOf(":")).trim(), d.slice(d.indexOf(":") + 1).trim()]),
  );
}

/** Renders the rock's view, expands inherited properties, and returns the `<th>` for `name`. */
async function rockRow(name: string) {
  mockServer({ loggedIn: "alice" });
  render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
  await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
  const rock = await screen.findByRole("article", { name: `a grey rock (#${ROCK})` });
  await unfoldInherited(rock);
  const rows = within(within(rock).getByRole("table")).getAllByRole("row");
  const row = rows.find((r) => r.querySelector("th code")?.textContent === name);
  if (!row) throw new Error(`no row for ${name}`);
  return row.querySelector("th")!;
}

describe("A row's icons", () => {
  /** Renders Alice's view with single-line text, multi-line text, and numeric properties. */
  async function aliceView(onOpenText?: () => void) {
    const server = mockServer({ loggedIn: "alice" });
    const own = (value: Value) => ({ value, owner: ALICE, perms: "rw", defines: true });
    Object.assign(server.obj(ALICE).props, {
      motto: own("Carpe diem."),
      age: own(30),
      story: own("Once upon a time.\nThe end."),
    });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} onOpenText={onOpenText} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    return screen.findByRole("article", { name: `Alice (#${ALICE})` });
  }

  /** Returns `[action, ariaLabel]` pairs for every action slot in property `name`'s row. */
  function slots(article: HTMLElement, name: string) {
    const rows = within(within(article).getByRole("table")).getAllByRole("row");
    const row = rows.find((r) => r.querySelector("th code")?.textContent === name);
    if (!row) throw new Error(`no row for ${name}`);
    const group = row.querySelector(`.${styles.valueLinks}`);
    return [...(group?.children ?? [])].map((slot) => {
      expect(slot.className).toBe(styles.slot);
      return [(slot as HTMLElement).dataset.action, slot.querySelector("button")?.getAttribute("aria-label") ?? null];
    });
  }

  it("keeps each kind in its own column: the pencil in one slot whether or not the row can be opened", async () => {
    const article = await aliceView(vi.fn());
    // Action slots stay aligned: edit first, open second (empty for numbers), overflow last.
    expect(slots(article, "motto")).toEqual([
      ["edit", "Edit motto"],
      ["open", "Open motto in the editor"],
      ["more", "More for motto"],
    ]);
    expect(slots(article, "age")).toEqual([
      ["edit", "Edit age"],
      ["open", null],
      ["more", "More for age"],
    ]);
    // Multi-line strings keep inline edit in the first slot and pane edit in the second.
    expect(slots(article, "story")).toEqual([
      ["edit", "Edit story here"],
      ["open", "Edit story"],
      ["more", "More for story"],
    ]);
    const pencil = within(article).getByRole("button", { name: "Edit age" });
    expect([pencil.title, pencil.querySelector("svg")?.dataset.icon]).toEqual(["Edit it here", "edit"]);
    const out = within(article).getByRole("button", { name: "Open motto in the editor" });
    expect([out.title, out.querySelector("svg")?.dataset.icon]).toEqual(["Open it in the editor", "open"]);
  });

  it("leaves the pencil's slot empty in a row she may only read: the editor's is in place in every row", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ROCK).props.label = { value: "granite", owner: MERLIN, perms: "r", defines: true };
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} onOpenText={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
    const rock = await screen.findByRole("article", { name: `a grey rock (#${ROCK})` });
    expect(slots(rock, "note")).toEqual([
      ["edit", "Edit note"], // Writable by anyone (rw).
      ["open", "Open note in the editor"],
    ]);
    expect(slots(rock, "label")).toEqual([
      ["edit", null],
      ["open", "Open label in the editor"],
    ]);
    // Non-owners cannot declare properties, so the overflow column is omitted.
    expect(within(rock).queryAllByRole("button", { name: /^More for / })).toEqual([]);
  });

  it("has a column only for a kind of action some row of the table has", async () => {
    const article = await aliceView(); // No editor pane callback.
    expect(slots(article, "motto")).toEqual([
      ["edit", "Edit motto"],
      ["more", "More for motto"],
    ]);
    expect(slots(article, "age")).toEqual([
      ["edit", "Edit age"],
      ["more", "More for age"],
    ]);
  });

  it("lines the slots up: each a control's width, at the end of the cell, so a kind's icons share a left edge", () => {
    // jsdom does not compute layout; check CSS rules here (Chromium E2E verifies rendered edges).
    expect(rule(".valueLinks")).toMatchObject({
      display: "flex",
      "justify-content": "flex-end",
      "margin-left": "auto",
    });
    expect(rule(".slot")).toMatchObject({ flex: "none", width: "var(--control)" });
  });
});

describe("Where a property is defined", () => {
  it("is a pill after its name, with a compact chip that has its full name", async () => {
    const th = await rockRow("weight"); // Inherited from Generic Thing.
    const code = th.querySelector("code")!;
    const line = code.parentElement!;
    expect(line.parentElement).toBe(th);
    expect(line.className).toBe(styles.propName);
    const pill = code.nextElementSibling as HTMLElement;
    expect(pill.className).toBe(styles.inherited);
    expect([...line.children]).toEqual([code, pill]);
    const chip = within(pill).getByRole("button", { name: `#${THING} Generic Thing` });
    expect(chip.className).toMatch(/compact/);
    expect(chip.title).toBe(`Generic Thing (#${THING})`);
    expect(within(pill).getByText("from").className).toBe(styles.from);
    expect(th.textContent).toBe(`weight from #${THING} Generic Thing`);
    expect(code.title).toBe(`weight, from #${THING}`);
  });

  it("reads the same in every row: its number and its whole name, whatever the name of the property", async () => {
    const th = await rockRow("weight");
    const rows = [...th.closest("table")!.querySelectorAll("tbody tr")].filter((r) => r.querySelector("th code"));
    const chips = rows.flatMap((r) => [...r.querySelectorAll<HTMLElement>(`th .${styles.inherited} button`)]);
    expect(chips.length).toBeGreaterThan(2);
    const byDefiner = new Map<string, Set<string>>();
    // Every chip displays #id, a full-name tooltip, and text-derived accessible labeling.
    for (const chip of chips) {
      const [number, name] = [...chip.children].map((c) => c.textContent);
      expect(number).toMatch(/^#\d+$/);
      expect(chip.title).toBe(`${name} (#${number!.slice(1)})`);
      expect(chip.getAttribute("aria-label")).toBeNull();
      byDefiner.set(chip.title, (byDefiner.get(chip.title) ?? new Set()).add(chip.outerHTML));
    }
    // Identical definers render identical chip markup across every row.
    for (const [title, drawn] of byDefiner) expect(drawn.size, title).toBe(1);
    expect([...byDefiner.keys()]).toContain(`Root Class (#${ROOT})`);
  });

  it("is not said of a property defined on the object itself", async () => {
    const th = await rockRow("note");
    await waitFor(() => expect(th.textContent).toBe("note"));
    expect(th.querySelector(`.${styles.inherited}`)).toBeNull();
    expect(th.querySelector("code")!.title).toBe("");
  });

  it("is the chip's own width, beside the name or under it, never cut shorter by the name beside it", async () => {
    // jsdom does not compute layout; check CSS rules here (Chromium E2E measures rendered chips).
    expect(rule(".propName")).toMatchObject({
      display: "flex",
      "flex-wrap": "wrap",
      "align-items": "center",
      "min-height": "var(--control)",
    });
    expect(rule(".propName > code")).toMatchObject({
      flex: "none",
      "max-width": "100%",
      "min-height": "var(--control)",
    });
    // Inheritance pill sizes to its content up to cell width and avoids container queries so long names do not shrink it.
    expect(rule(".inherited")).toMatchObject({
      display: "flex",
      flex: "0 1 auto",
      "min-width": "0",
      "max-width": "100%",
      overflow: "hidden",
      "white-space": "nowrap",
    });
    expect(rule(".inherited")["container-type"]).toBeUndefined();
    // Compact chip truncates only the name at 9em while keeping #id visible.
    const chip = await stylesheet("ObjChip.module.css");
    expect(cssRule(chip, ".compact .name")).toEqual({ "max-width": "9em" });
    // Grid keeps the #id column auto-sized and lets the name column shrink.
    expect(cssRule(chip, ".chip")).toMatchObject({ "grid-template-columns": "auto minmax(0, auto)" });
    expect(css).not.toMatch(/\.inherited[^{]*>[^{]*\{[^}]*(max-width|display: none|visibility)/);
    // Container queries target `.browser` (pane width) so inheritance chips wrap consistently across all rows.
    expect(rule(".browser")["container-type"]).toBe("inline-size");
    for (const selector of [".propName", ".propName > code", ".inherited"]) {
      expect(rule(selector)["container-type"], selector).toBeUndefined();
    }
    expect(rule(".from")).toMatchObject({ display: "none" });
    expect(css).toMatch(/@container \(max-width: 48rem\) \{\s*\.inherited \{\s*flex-basis: 100%;\s*\}/);
    expect(css).toMatch(/@container \(min-width: 48rem\) \{\s*\.from \{\s*display: inline;/);
  });
});

describe("The fold of the inherited properties", () => {
  /** Returns the property table, inherited fold button, and current row helper for article `name`. */
  async function tableOf(name: string) {
    const article = await screen.findByRole("article", { name });
    const table = within(article).getByRole("table");
    const fold = within(article).getByRole("button", { name: /^Inherited \d+ propert/ });
    return { table, fold, rows: () => within(table).getAllByRole("row") };
  }

  // Keep table headers mounted when collapsed so opening the fold does not shift its vertical position.
  it("stays where it is as it opens: the table's headers above it, folded or not, and its rows under it", async () => {
    mockServer({ loggedIn: "alice" });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    // First Room inherits all properties (fold is the only body row); Rock has one own property above it.
    for (const [name, own] of [[`The First Room (#${FIRST_ROOM})`, 0], [`a grey rock (#${ROCK})`, 1]] as const) {
      if (own > 0) await userEvent.click(await screen.findByRole("button", { name: `#${ROCK} a grey rock` }));
      const { table, fold, rows } = await tableOf(name);
      const header = rows()[0];
      expect(header.parentElement?.tagName, name).toBe("THEAD");
      expect(within(header).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Name", "Value", "Perms"]);
      const folded = rows();
      expect(folded.indexOf(fold.closest("tr")!), name).toBe(1 + own);
      expect(folded, name).toHaveLength(2 + own);
      await userEvent.click(fold);
      expect(fold.getAttribute("aria-expanded")).toBe("true");
      // Expanding appends inherited rows below the fold without altering header or preceding rows.
      const open = rows();
      expect(open.slice(0, 2 + own), name).toEqual(folded);
      expect(open.length, name).toBeGreaterThan(folded.length);
      expect(table.querySelector("thead")?.nextElementSibling?.contains(fold), name).toBe(own === 0);
      await userEvent.click(fold);
      expect(rows(), name).toEqual(folded);
    }
  });
});
