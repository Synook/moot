// Tests interactive object names and links (`Part`) in transcript blocks, context menus
// (including the "More…" submenu in Play view), keyboard navigation, and plain-text copy.

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { lineSent, thingCommands } from "../../commands";
import { ALICE, FIRST_ROOM, MERLIN, PET, ROCK, THING, type MockServer } from "../../mock/server";
import { partText, type NamePart, type OfferedCommand, type Part, type Value } from "../../moot";
import { atWidth, cssMedia, cssRule, cssRules, make, mockServer, startIn, stylesheet } from "../../test/helpers";
import { continuesBlock, GAG, MENU_ACCEPT_FIRST, MENU_ANSWER_FIRST, SEND_MESSAGE, type Line } from "./Console";
import { MENU_MORE } from "../objects/Parts";
import type { Mode } from "../workspace/Workspace";
import styles from "../objects/Parts.module.css";

const merlin: NamePart = { id: MERLIN, name: "Merlin", kind: "player" };
const rock: NamePart = { id: ROCK, name: "a grey rock", kind: "thing" };
/** Build `{ text, parts }` from structured `Part` segments. */
const told = (...parts: Part[]) => ({ text: parts.map(partText).join(""), parts });

/**
 * Render the app as Alice (with Merlin idle in the room) and wait for the console connection.
 * Supports toggling programmer grants, furnishing sample objects, mode, and custom setup via `before`.
 */
async function connected(
  options: {
    programmer?: boolean;
    roomEvents?: boolean;
    furnish?: boolean;
    mode?: Mode;
    before?: (server: MockServer, things: ReturnType<MockServer["furnish"]> | null) => void;
  } = {},
) {
  startIn(options.mode ?? "play");
  const server = mockServer({ loggedIn: "alice", roomEvents: options.roomEvents ?? true });
  server.statuses.set(MERLIN, "idle");
  if (options.programmer === false) server.grants.set(ALICE, []);
  const things = options.furnish ? server.furnish() : null;
  options.before?.(server, things);
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  const input = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
  return { server, log, input, things };
}

/** Simulate a touch tap on an interactive target (pointerDown, focus, pointerUp, click). */
function tap(target: HTMLElement) {
  fireEvent.pointerDown(target, { pointerType: "touch" });
  target.focus();
  fireEvent.pointerUp(target, { pointerType: "touch" });
  fireEvent.click(target, { detail: 1 });
}

/** Simulate a touch tap on non-focusable text (pointer events followed by compatibility mouse events). */
function tapText(target: HTMLElement) {
  fireEvent.pointerDown(target, { pointerType: "touch" });
  fireEvent.pointerUp(target, { pointerType: "touch" });
  fireEvent.mouseDown(target);
  fireEvent.mouseUp(target);
  fireEvent.click(target, { detail: 1 });
}

/** Find the transcript paragraph or pre block with exact text content `text`. */
async function blockOf(log: HTMLElement, text: string): Promise<HTMLElement> {
  return within(log).findByText((_, el) => (el?.tagName === "P" || el?.tagName === "PRE") && el.textContent === text);
}

/** Extract `[text, kind, "name" | "link"]` tuples for every interactive part in `block`. */
const namesIn = (block: HTMLElement) =>
  within(block)
    .queryAllByRole("button")
    .map((b) => [b.textContent, b.dataset.part, b.className.includes(styles.link) ? "link" : "name"]);

/** Find the open context menu by its accessible name. */
const menuNamed = (name: string | RegExp) => screen.getByRole("menu", { name });
const items = (menu: HTMLElement) => within(menu).getAllByRole("menuitem").map((b) => b.textContent);
/** Find the "More…" submenu toggle button inside `menu`. */
const moreIn = (menu: HTMLElement) => within(menu).getByRole("menuitem", { name: MENU_MORE });
/** Extract menu item labels inside the expanded "More…" group. */
const keptIn = (menu: HTMLElement) => items(within(menu).getByRole("group", { name: MENU_MORE }));

describe("Console, the names the world marks", () => {
  it("marks a player's name firmly, with no dot, and a thing's quietly, in the line's words", async () => {
    const { server, log } = await connected();
    server.socket.emit({ type: "text", run: 40, ...told(merlin, " hands ", rock, " to you.") });
    const block = await blockOf(log, "Merlin hands a grey rock to you.");
    expect(namesIn(block)).toEqual([
      ["Merlin", "player", "name"],
      ["a grey rock", "thing", "name"],
    ]);
    const [player, thing] = within(block).getAllByRole("button");
    // Regular text lines highlight object names without status dots (dots only appear on room cards).
    for (const name of [player, thing]) expect(name.className.split(" ")).toEqual([styles.mark, styles.name]);
    expect(player.querySelector("[data-status]")).toBeNull();
    expect(thing.querySelector("[data-status]")).toBeNull();
    // Each button links its kind via hidden `aria-describedby` elements outside the transcript log.
    const said = (el: HTMLElement) =>
      el
        .getAttribute("aria-describedby")!
        .split(" ")
        .map((id) => document.getElementById(id)?.textContent);
    expect(said(player)).toEqual(["player"]);
    expect(said(thing)).toEqual(["thing"]);
    expect(player.getAttribute("aria-haspopup")).toBe("menu");
    expect(player.getAttribute("aria-expanded")).toBe("false");
    expect(log.contains(document.getElementById(player.getAttribute("aria-describedby")!.split(" ")[0])!)).toBe(false);

    // Inline name highlights use `box-decoration-break: clone` across wrapped lines.
    const css = await stylesheet("Parts.module.css");
    expect(cssRule(css, ".mark")).toMatchObject({ background: "var(--name-thing)", "box-decoration-break": "clone" });
    expect(cssRule(css, '.mark[data-part="player"]')).toMatchObject({
      background: "var(--name-player)",
      "box-shadow": "inset 0 -1px 0 var(--name-player-edge)",
    });
  });

  // Whole-pixel vertical padding (`0 0.15em 1px`) avoids Chromium subpixel baseline shifts inside inline marks;
  // assert that no other layout property shifts inline parts off the text baseline.
  it("pads a mark by whole pixels, none above and one below, and nothing else moves a name in its line", async () => {
    const css = await stylesheet("Parts.module.css");
    expect(cssRule(css, ".mark").padding).toBe("0 0.15em 1px");
    const moves = /^(padding(-top|-bottom|-block)?|line-height|vertical-align|display|position|top|transform)$/;
    const set = cssRules(css)
      .filter(({ selector }) => /\.(mark|name|link|plain|together)\b/.test(selector))
      .flatMap(({ selector, declarations }) =>
        Object.keys(declarations)
          .filter((property) => moves.test(property))
          .map((property) => `${selector} ${property}`),
      );
    expect(set).toEqual([".mark padding"]);
  });

  it("gives no dot to a player the location does not list, nor to one it says nothing of", async () => {
    const { server, log } = await connected();
    const far = { id: 99, name: "Juniper", kind: "player" } as const;
    server.socket.emit({ type: "text", run: 41, ...told(far, " pages you.") });
    const block = await blockOf(log, "Juniper pages you.");
    expect(within(block).getByRole("button").querySelector("[data-status]")).toBeNull();
  });

  it("draws a link as a link, the verb's own words, with no mark, and its menu says the object's real name", async () => {
    const { server, log } = await connected();
    const lamp: NamePart = { id: ROCK, name: "a grey rock", kind: "thing", words: "A stone that hums" };
    const via = [{ id: 24, name: "vex" }];
    server.socket.emit({ type: "text", run: 42, via, ...told(lamp, " sits by ", merlin, ".") });
    const block = await blockOf(log, "via vex: A stone that hums sits by Merlin.");
    expect(namesIn(block)).toEqual([
      ["A stone that hums", "thing", "link"],
      ["Merlin", "player", "name"],
    ]);
    const link = within(block).getByRole("button", { name: "A stone that hums" });
    expect(link.className).not.toContain(styles.mark);
    const css = await stylesheet("Parts.module.css");
    expect(cssRule(css, ".link")).toMatchObject({ color: "var(--accent)", "text-decoration": "underline" });
    expect(cssRule(css, ".link").background).toBeUndefined();

    await userEvent.click(link);
    const menu = menuNamed(`a grey rock thing #${ROCK}`);
    expect(link.getAttribute("aria-expanded")).toBe("true");
    // Menu header reveals the canonical object name, kind, and ID.
    const head = document.getElementById(menu.getAttribute("aria-labelledby")!)!;
    expect(head.textContent).toBe(`a grey rock thing #${ROCK}`);
    expect(head.querySelector(`.${styles.mark}`)?.textContent).toBe("a grey rock");
    // Menu mounts outside `role="log"` so opening it is not announced as new output.
    expect(log.contains(menu)).toBe(false);
  });

  it("marks a long name padded with spaces whole, its padding in the mark, as the menu's first line has it", async () => {
    const { server, log } = await connected();
    const name = "   Merlin pages you: the world will end in five minutes, so come to the garden at once   ";
    const padded: NamePart = { id: 77, name, kind: "thing" };
    server.socket.emit({ type: "text", run: 43, ...told("You see", padded, "here.") });
    const block = await blockOf(log, `You see${name}here.`);
    const mark = within(block).getByRole("button");
    expect(mark.textContent).toBe(name); // Leading and trailing spaces stay inside the mark.
    expect(mark.dataset.part).toBe("thing");
    await userEvent.click(mark);
    const head = document.getElementById(menuNamed(/thing #77$/).getAttribute("aria-labelledby")!)!;
    expect(head.querySelector(`.${styles.mark}`)?.textContent).toBe(name);
    // `white-space: pre-wrap` preserves spaces in both transcript lines and menu headers.
    const sheet = await stylesheet("Console.module.css");
    expect(cssRule(sheet, ".output p")["white-space"]).toBe("pre-wrap");
    expect(cssRule(await stylesheet("Parts.module.css"), ".head")["white-space"]).toBe("pre-wrap");
  });

  it("joins the parts of a block's lines as it joins their text, a line with none by its text", async () => {
    const { server, log } = await connected();
    server.socket.emit({ type: "text", run: 44, ...told("You see ", rock, ".") });
    server.socket.emit({ type: "text", run: 44, text: "Nothing else." });
    server.socket.emit({ type: "text", run: 44, ...told(merlin, " is here.") });
    const block = await blockOf(log, "You see a grey rock.\nNothing else.\nMerlin is here.");
    expect(namesIn(block)).toEqual([
      ["a grey rock", "thing", "name"],
      ["Merlin", "player", "name"],
    ]);
    // Roving tabindex gives the whole block a single tab stop.
    expect(within(block).getAllByRole("button").map((b) => b.tabIndex)).toEqual([0, -1]);

    // Verify `continuesBlock` preserves plain lines and merges structured `parts` when present.
    const line = (id: number, text: string, parts?: Part[]): Line => ({
      id,
      kind: "text",
      text,
      run: 1,
      ...(parts ? { parts } : {}),
    });
    expect(continuesBlock(line(1, "a"), line(2, "b"))).toEqual(line(1, "a\nb"));
    const joined = line(1, "a\na grey rock", ["a", "\n", rock]);
    expect(continuesBlock(line(1, "a"), line(2, "a grey rock", [rock]))).toEqual(joined);
    const after = line(1, "Merlin\nb", [merlin, "\n", "b"]);
    expect(continuesBlock(line(1, "Merlin", [merlin]), line(2, "b"))).toEqual(after);
  });

  it("draws an event with no parts, or with parts that do not hold, from its text, as before", async () => {
    const { server, log } = await connected();
    server.socket.emit({ type: "text", run: 45, text: "Juniper pages you: meet me here." });
    server.socket.emit({ type: "text", run: 46, text: "Merlin waves.", parts: [merlin, " bows."] });
    expect(namesIn(await blockOf(log, "Juniper pages you: meet me here."))).toEqual([]);
    expect(namesIn(await blockOf(log, "Merlin waves."))).toEqual([]);
  });

  it("marks the names in an error that ends a task, as in text", async () => {
    const { server, log } = await connected();
    server.socket.emit({ type: "error", via: [{ id: 24, name: "vex" }], ...told(rock, " won't budge.") });
    const error = await blockOf(log, "via vex: a grey rock won't budge.");
    expect(error.tagName).toBe("PRE");
    expect(namesIn(error)).toEqual([["a grey rock", "thing", "name"]]);
  });
});

describe("Console, a name's menu", () => {
  it("offers Look and the thing's commands in reach, each by its name, sending its number, Examine under More…", async () => {
    const { server, log, input, things } = await connected({ furnish: true });
    const { lamp } = things!;
    await userEvent.type(input, "look lamp{Enter}");
    const block = await blockOf(log, "a brass lamp\nIt hums to itself. Its maker left it here.");
    expect(namesIn(block)).toEqual([
      ["a brass lamp", "thing", "name"],
      ["Its maker", "player", "link"],
    ]);
    await userEvent.click(within(block).getByRole("button", { name: "Its maker" }));
    expect(items(menuNamed(`Alice player #${ALICE}`))).toEqual(["Look", MENU_MORE]);
    await userEvent.keyboard("{Escape}");
    await userEvent.click(within(block).getByRole("button", { name: "a brass lamp" }));
    const menu = menuNamed(`a brass lamp thing #${lamp}`);
    expect(items(menu)).toEqual(["Look", "rub a brass lamp", "engrave <text> on a brass lamp", MENU_MORE]);
    expect(document.activeElement).toBe(within(menu).getByRole("menuitem", { name: "Look" }));

    // Complete commands send `#id` to the server while echoing the display name in the transcript.
    await userEvent.click(within(menu).getByRole("menuitem", { name: "rub a brass lamp" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `rub #${lamp}` });
    expect(screen.queryByRole("menu")).toBeNull();
    await within(log).findByText("› rub a brass lamp");
    await within(log).findByText("You rub the lamp. It hums louder.");
    expect(document.activeElement).toBe(input); // Mouse click restores focus to the command input.

    // Look and Examine send `#id` and echo the display name without exposing `#id`.
    const again = () => within(log).getAllByRole("button", { name: "a brass lamp" })[0];
    await userEvent.click(again());
    await userEvent.click(within(menuNamed(/^a brass lamp/)).getByRole("menuitem", { name: "Look" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `look #${lamp}` });
    await within(log).findByText("› look a brass lamp");
    await userEvent.click(again());
    await userEvent.click(moreIn(menuNamed(/^a brass lamp/)));
    await userEvent.click(within(menuNamed(/^a brass lamp/)).getByRole("menuitem", { name: "Examine" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `@examine #${lamp}` });
    await within(log).findByText("› @examine a brass lamp");
    const card = await within(log).findByRole("region", { name: `a brass lamp (#${lamp})` });
    expect(within(card).getByRole("blockquote", { name: "Description" }).textContent).toBe(
      "It hums to itself. Its maker left it here.",
    );
    expect(within(log).queryByText(new RegExp(`^› .*#${lamp}`))).toBeNull(); // Echo never exposes raw `#id`.

    // Commands with argument slots prefill the input, place the caret in the slot, and do not send yet.
    const count = server.socket.sent.length;
    await userEvent.click(again());
    const engrave = "engrave <text> on a brass lamp";
    await userEvent.click(within(menuNamed(/^a brass lamp/)).getByRole("menuitem", { name: engrave }));
    expect(input.value).toBe("engrave  on a brass lamp");
    expect([input.selectionStart, input.selectionEnd]).toEqual([8, 8]);
    expect(document.activeElement).toBe(input);
    expect(server.socket.sent).toHaveLength(count);
    await userEvent.keyboard(`hello{Enter}`);
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `engrave hello on #${lamp}` });
    await within(log).findByText("› engrave hello on a brass lamp");
  });

  it("offers a programmer Open in Objects, under More…, which shows the object there, and anyone else not", async () => {
    const { server, log } = await connected();
    server.socket.emit({ type: "text", run: 47, ...told("You see ", rock, ".") });
    await userEvent.click(within(await blockOf(log, "You see a grey rock.")).getByRole("button"));
    const menu = menuNamed(`a grey rock thing #${ROCK}`);
    expect(items(menu)).toEqual(["Look", MENU_MORE]);
    await userEvent.click(moreIn(menu));
    expect(items(menu)).toEqual(["Look", MENU_MORE, "Examine", "Open in Objects"]);
    await userEvent.click(within(menu).getByRole("menuitem", { name: "Open in Objects" }));
    expect(await screen.findByRole("article", { name: `a grey rock (#${ROCK})` })).toBeDefined();
    expect(screen.getByRole("button", { name: "Build" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("offers one who does not program the commands alone", async () => {
    const { server, log } = await connected({ programmer: false });
    server.socket.emit({ type: "text", run: 48, ...told(merlin, " waves.") });
    await userEvent.click(within(await blockOf(log, "Merlin waves.")).getByRole("button"));
    const menu = menuNamed(`Merlin player #${MERLIN}`);
    expect(items(menu)).toEqual(["Look", SEND_MESSAGE, MENU_MORE]);
    await userEvent.click(moreIn(menu));
    expect(items(menu)).toEqual(["Look", SEND_MESSAGE, MENU_MORE, "Examine", GAG]);
  });

  it("offers no command while a question waits for its answer, nor while the terms wait, and says why", async () => {
    const { server, log } = await connected({ programmer: false });
    server.socket.emit({ type: "text", run: 49, ...told("You see ", rock, ".") });
    const block = await blockOf(log, "You see a grey rock.");
    server.socket.emit({ type: "prompt", text: "Well?", task: "t1", from: null, owner: null });
    await screen.findByRole("region", { name: "Question" });
    await userEvent.click(within(block).getByRole("button"));
    expect(screen.queryByRole("menu")).toBeNull(); // No menu items available.
    expect(screen.getByText(MENU_ANSWER_FIRST)).toBeDefined();
    expect(screen.getByText(`thing #${ROCK}`)).toBeDefined(); // Popover header still identifies the object.
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByText(MENU_ANSWER_FIRST)).toBeNull();
    expect(document.activeElement).toBe(within(block).getByRole("button")); // Focus returns to the trigger.

    server.socket.emit({ type: "prompt_end", task: "t1", reason: "answered" });
    server.socket.emit({ type: "system", kind: "accept_terms", text: "The terms have changed." });
    await screen.findByRole("region", { name: "Accept the terms" });
    await userEvent.click(within(block).getByRole("button"));
    expect(screen.getByText(MENU_ACCEPT_FIRST)).toBeDefined();
  });

  it("works by a finger's tap too, the command line not taking the focus, which would open a phone's keyboard", async () => {
    const { server, log, input } = await connected();
    server.socket.emit({ type: "text", run: 55, ...told(merlin, " waves.") });
    tap(within(await blockOf(log, "Merlin waves.")).getByRole("button"));
    tap(within(menuNamed(`Merlin player #${MERLIN}`)).getByRole("menuitem", { name: "Look" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `look #${MERLIN}` });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).not.toBe(input);
  });

  // On touch screens, immediately sent menu commands avoid focusing the input (preventing the soft keyboard),
  // whereas slot-filling commands focus the input so the user can type the remaining argument.
  it("on a touch screen, sends a command with no keyboard opened, and focuses the line for one with a slot", async () => {
    atWidth(390, "coarse");
    const { server, log, input, things } = await connected({ furnish: true });
    const { lamp } = things!;
    expect(document.activeElement).not.toBe(input); // Does not auto-focus on mount on touch screens.
    server.socket.emit({ type: "text", run: 56, ...told({ id: lamp, name: "a brass lamp", kind: "thing" }, " hums.") });
    const name = within(await blockOf(log, "a brass lamp hums.")).getByRole("button");
    const choose = async (item: string, how: "tap" | "click") => {
      tap(name);
      const menu = menuNamed(`a brass lamp thing #${lamp}`);
      if (!within(menu).queryByRole("menuitem", { name: item })) tap(moreIn(menu)); // Examine is hidden under More…
      expect(document.activeElement).not.toBe(input);
      const chosen = within(menu).getByRole("menuitem", { name: item });
      if (how === "tap") tap(chosen);
      else await userEvent.click(chosen); // Simulated mouse click.
      expect(screen.queryByRole("menu")).toBeNull();
    };

    for (const [item, line] of [
      ["Look", `look #${lamp}`],
      ["Examine", `@examine #${lamp}`],
      ["rub a brass lamp", `rub #${lamp}`],
    ]) {
      for (const how of ["tap", "click"] as const) {
        await choose(item, how);
        expect(server.socket.sent.at(-1)).toEqual({ type: "command", line });
        expect(document.activeElement).not.toBe(input);
      }
    }

    // Slot-filling commands populate the input, place the caret in the slot, and focus the input.
    const count = server.socket.sent.length;
    await choose("engrave <text> on a brass lamp", "tap");
    expect(input.value).toBe("engrave  on a brass lamp");
    expect([input.selectionStart, input.selectionEnd]).toEqual([8, 8]);
    expect(document.activeElement).toBe(input);
    expect(server.socket.sent).toHaveLength(count);
  });

  it("with a fine pointer, focuses the line after a command clicked, not tapped, and after one with a slot", async () => {
    atWidth(1440, "fine");
    const { server, log, input, things } = await connected({ furnish: true });
    const { lamp } = things!;
    server.socket.emit({ type: "text", run: 57, ...told({ id: lamp, name: "a brass lamp", kind: "thing" }, " hums.") });
    const name = within(await blockOf(log, "a brass lamp hums.")).getByRole("button");
    const menu = () => menuNamed(`a brass lamp thing #${lamp}`);

    await userEvent.click(name);
    await userEvent.click(within(menu()).getByRole("menuitem", { name: "Look" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `look #${lamp}` });
    expect(document.activeElement).toBe(input);

    tap(name); // Touch tap on a fine-pointer device.
    tap(moreIn(menu()));
    tap(within(menu()).getByRole("menuitem", { name: "Examine" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `@examine #${lamp}` });
    expect(document.activeElement).not.toBe(input);

    await userEvent.click(name);
    await userEvent.click(within(menu()).getByRole("menuitem", { name: "engrave <text> on a brass lamp" }));
    expect(input.value).toBe("engrave  on a brass lamp");
    expect(document.activeElement).toBe(input);
  });

  it("on a touch screen, closes on a tap outside it with no keyboard opened, and on Escape gives its name the focus", async () => {
    atWidth(390, "coarse");
    const { server, log, input } = await connected();
    server.socket.emit({ type: "text", run: 58, ...told(merlin, " waves.") });
    const block = await blockOf(log, "Merlin waves.");
    const name = within(block).getByRole("button");

    // Tapping the transcript closes the menu without focusing the command line.
    tap(name);
    expect(menuNamed(`Merlin player #${MERLIN}`)).toBeDefined();
    tapText(within(log).getByText(`Connected as Alice (#${ALICE}).`));
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).not.toBe(input);
    // With no menu open, tapping the transcript focuses the command line.
    tapText(within(log).getByText(`Connected as Alice (#${ALICE}).`));
    expect(document.activeElement).toBe(input);

    // Escape returns focus to the triggering name button, not the command line.
    tap(name);
    expect(document.activeElement).toBe(within(menuNamed(/^Merlin/)).getByRole("menuitem", { name: "Look" }));
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(name);

    // On a fine-pointer device, clicking outside closes the menu and focuses the command line.
    atWidth(1440, "fine");
    await userEvent.click(name);
    await userEvent.click(within(log).getByText(`Connected as Alice (#${ALICE}).`));
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(input);
  });

  it("closes on a press outside it, and on a tap of its own name again", async () => {
    const { server, log } = await connected();
    server.socket.emit({ type: "text", run: 50, ...told(merlin, " and ", rock, ".") });
    const block = await blockOf(log, "Merlin and a grey rock.");
    const [player, thing] = within(block).getAllByRole("button");
    await userEvent.click(player);
    expect(menuNamed(`Merlin player #${MERLIN}`)).toBeDefined();
    await userEvent.click(player);
    expect(screen.queryByRole("menu")).toBeNull();
    expect(player.getAttribute("aria-expanded")).toBe("false");

    await userEvent.click(player);
    await userEvent.click(log);
    expect(screen.queryByRole("menu")).toBeNull();
    // Clicking another name replaces the open menu.
    await userEvent.click(player);
    await userEvent.click(thing);
    expect(screen.getAllByRole("menu")).toHaveLength(1);
    expect(menuNamed(`a grey rock thing #${ROCK}`)).toBeDefined();
  });
});

describe("Console, a name's menu, More… while playing", () => {
  /** Interleaves world and meta (`@`) commands on the lamp: `rub`, `@lock`, `engrave`, `@unlock`. */
  function metaToo(server: MockServer, things: ReturnType<MockServer["furnish"]> | null) {
    const lamp = server.objects.get(things!.lamp)!;
    const { rub, engrave } = lamp.verbs;
    const lock = { ...rub, commands: ["@lock <this> with <key>"] };
    lamp.verbs = { rub, lock, engrave, unlock: { ...rub, commands: ["@unlock <this>"] } };
  }
  const PLAYING = ["Look", "rub a brass lamp", "engrave <text> on a brass lamp", MENU_MORE];
  const KEPT = ["Examine", "@lock a brass lamp with <key>", "@unlock a brass lamp", "Open in Objects"];

  /** Connects with the furnished lamp (augmented by `metaToo`) and emits a line naming it. */
  async function lampName(mode: Mode = "play") {
    const { server, log, input, things } = await connected({ furnish: true, before: metaToo, mode });
    const lamp = things!.lamp;
    server.socket.emit({ type: "text", run: 70, ...told({ id: lamp, name: "a brass lamp", kind: "thing" }, " hums.") });
    const name = within(await blockOf(log, "a brass lamp hums.")).getByRole("button");
    return { server, log, input, lamp, name, menu: () => menuNamed(`a brass lamp thing #${lamp}`) };
  }

  it("shows Look and the world's commands, then More…, last, which shows Examine, the @ commands and Open in Objects", async () => {
    const { name, menu } = await lampName();
    await userEvent.click(name);
    expect(items(menu())).toEqual(PLAYING);
    const more = moreIn(menu());
    expect(more.tagName).toBe("BUTTON"); // Native button with menuitem role so screen readers announce it in the menu.
    expect(more.getAttribute("aria-expanded")).toBe("false");
    expect(more.hasAttribute("aria-controls")).toBe(false);
    expect(within(menu()).queryByRole("group")).toBeNull();

    // Clicking More… expands the group in place and moves focus to its first item.
    await userEvent.click(more);
    expect(screen.getAllByRole("menu")).toHaveLength(1);
    expect(items(menu())).toEqual([...PLAYING, ...KEPT]);
    expect(keptIn(menu())).toEqual(KEPT);
    const group = within(menu()).getByRole("group", { name: MENU_MORE });
    expect(more.getAttribute("aria-expanded")).toBe("true");
    expect(more.getAttribute("aria-controls")).toBe(group.id);
    expect(document.activeElement).toBe(within(group).getByRole("menuitem", { name: "Examine" }));

    // Clicking More… again collapses the group and keeps focus on the toggle.
    await userEvent.click(more);
    expect(items(menu())).toEqual(PLAYING);
    expect(more.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(more);

    // Closing and reopening the menu resets More… to collapsed.
    await userEvent.click(more);
    await userEvent.keyboard("{Escape}");
    await userEvent.click(name);
    expect(moreIn(menu()).getAttribute("aria-expanded")).toBe("false");
    expect(items(menu())).toEqual(PLAYING);
  });

  it("gives a thing whose commands are all meta ones Look and More…", async () => {
    let cat = 0;
    const { server, log } = await connected({
      before: (server) => {
        cat = make(server, { parent: PET, name: "a tabby cat", where: "here" }).id; // Inherits only `@lock <this> with <key>`.
      },
    });
    server.socket.emit({ type: "text", run: 71, ...told({ id: cat, name: "a tabby cat", kind: "thing" }, " purrs.") });
    await userEvent.click(within(await blockOf(log, "a tabby cat purrs.")).getByRole("button"));
    const menu = menuNamed(`a tabby cat thing #${cat}`);
    expect(items(menu)).toEqual(["Look", MENU_MORE]);
    await userEvent.click(moreIn(menu));
    expect(keptIn(menu)).toEqual(["Examine", "@lock a tabby cat with <key>", "Open in Objects"]);
  });

  // While a prompt or terms gate is active, command items are omitted because the next line is not a command.
  // Open in Objects still works (it sends no command) and stays under More… for programmers; non-programmers see no menu items.
  it("while a question or the terms wait, says why it offers no command, and keeps Open in Objects behind More…", async () => {
    const { server, log } = await connected();
    server.socket.emit({ type: "text", run: 72, ...told("You see ", rock, ".") });
    const block = await blockOf(log, "You see a grey rock.");
    server.socket.emit({ type: "prompt", text: "Well?", task: "t1", from: null, owner: null });
    await screen.findByRole("region", { name: "Question" });
    await userEvent.click(within(block).getByRole("button"));
    const menu = menuNamed(`a grey rock thing #${ROCK}`);
    expect(screen.getByText(MENU_ANSWER_FIRST)).toBeDefined();
    expect(items(menu)).toEqual([MENU_MORE]);
    expect(document.activeElement).toBe(moreIn(menu)); // Focuses the first available item when the menu opens.
    await userEvent.keyboard("{Enter}");
    expect(keptIn(menu)).toEqual(["Open in Objects"]);
    expect(document.activeElement).toBe(within(menu).getByRole("menuitem", { name: "Open in Objects" }));
    await userEvent.keyboard("{Escape}");

    server.socket.emit({ type: "prompt_end", task: "t1", reason: "answered" });
    server.socket.emit({ type: "system", kind: "accept_terms", text: "The terms have changed." });
    await screen.findByRole("region", { name: "Accept the terms" });
    await userEvent.click(within(block).getByRole("button"));
    expect(screen.getByText(MENU_ACCEPT_FIRST)).toBeDefined();
    const gated = menuNamed(`a grey rock thing #${ROCK}`);
    expect(items(gated)).toEqual([MENU_MORE]);
    await userEvent.click(moreIn(gated));
    await userEvent.click(within(gated).getByRole("menuitem", { name: "Open in Objects" }));
    expect(await screen.findByRole("article", { name: `a grey rock (#${ROCK})` })).toBeDefined();
    expect(screen.getByRole("button", { name: "Build" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("has no More… where nothing would be under it: for one who does not program, while a question waits", async () => {
    const { server, log } = await connected({ programmer: false });
    server.socket.emit({ type: "text", run: 73, ...told("You see ", rock, ".") });
    const block = await blockOf(log, "You see a grey rock.");
    server.socket.emit({ type: "prompt", text: "Well?", task: "t1", from: null, owner: null });
    await screen.findByRole("region", { name: "Question" });
    await userEvent.click(within(block).getByRole("button"));
    expect(screen.getByText(MENU_ANSWER_FIRST)).toBeDefined();
    expect(screen.queryByRole("menuitem")).toBeNull();
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("goes through More… and what it shows by the arrow keys, Enter and Space opening it, Escape closing the menu", async () => {
    const { server, log, input, lamp, name, menu } = await lampName();
    name.focus();
    await userEvent.keyboard("{Enter}");
    const [look, , , more] = within(menu()).getAllByRole("menuitem");
    expect(document.activeElement).toBe(look);
    await userEvent.keyboard("{End}");
    expect(document.activeElement).toBe(more);
    await userEvent.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(look); // Wraps to the first item.
    await userEvent.keyboard("{ArrowUp}");
    expect(document.activeElement).toBe(more);

    // Enter expands More… and focuses its first item; arrow keys cycle through the full menu.
    await userEvent.keyboard("{Enter}");
    expect(more.getAttribute("aria-expanded")).toBe("true");
    const [examine, lock, , open] = within(within(menu()).getByRole("group")).getAllByRole("menuitem");
    expect(document.activeElement).toBe(examine);
    await userEvent.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(lock);
    await userEvent.keyboard("{ArrowUp}{ArrowUp}");
    expect(document.activeElement).toBe(more);
    await userEvent.keyboard("{End}");
    expect(document.activeElement).toBe(open);
    await userEvent.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(look);

    // Space toggles More…, keeping focus on it when collapsing.
    await userEvent.keyboard("{ArrowUp}{ArrowUp}{ArrowUp}{ArrowUp}{ArrowUp}");
    expect(document.activeElement).toBe(more);
    await userEvent.keyboard(" ");
    expect(more.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(more);
    expect(items(menu())).toEqual(PLAYING);
    await userEvent.keyboard(" ");
    expect(document.activeElement).toBe(within(menu()).getByRole("menuitem", { name: "Examine" }));

    // Escape from inside the expanded group closes the menu and returns focus to the name.
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(name);

    // Selecting an item under More… via keyboard sends by object ID, echoes by name, and focuses the input.
    await userEvent.keyboard("{Enter}{End}{Enter}{ArrowDown}{ArrowDown}{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `@unlock #${lamp}` });
    await within(log).findByText("› @unlock a brass lamp");
    expect(document.activeElement).toBe(input);
  });

  it("opens More… by a finger's tap, with no keyboard opened, and runs what it shows as it ran before", async () => {
    atWidth(390, "coarse");
    const { server, log, input, lamp, name, menu } = await lampName();
    const under = (item: string) => {
      tap(name);
      tap(moreIn(menu()));
      expect(screen.getAllByRole("menu")).toHaveLength(1); // Tapping More… keeps the menu open.
      expect(moreIn(menu()).getAttribute("aria-expanded")).toBe("true");
      expect(document.activeElement).toBe(within(menu()).getByRole("menuitem", { name: "Examine" }));
      tap(within(menu()).getByRole("menuitem", { name: item }));
      expect(screen.queryByRole("menu")).toBeNull();
    };

    // Immediate commands send by object ID, echo by name, and avoid focusing the input.
    under("Examine");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `@examine #${lamp}` });
    await within(log).findByText("› @examine a brass lamp");
    expect(document.activeElement).not.toBe(input);
    under("@unlock a brass lamp");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `@unlock #${lamp}` });
    await within(log).findByText("› @unlock a brass lamp");
    expect(document.activeElement).not.toBe(input);

    // Slot-filling commands populate the input by name, place the caret in the slot, and focus the input without sending.
    const count = server.socket.sent.length;
    under("@lock a brass lamp with <key>");
    expect(input.value).toBe("@lock a brass lamp with ");
    expect([input.selectionStart, input.selectionEnd]).toEqual([24, 24]);
    expect(document.activeElement).toBe(input);
    expect(server.socket.sent).toHaveLength(count);
    await userEvent.keyboard("me{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `@lock #${lamp} with me` });
    await within(log).findByText("› @lock a brass lamp with me");

    // Open in Objects switches to Build view and selects the object.
    under("Open in Objects");
    expect(await screen.findByRole("article", { name: `a brass lamp (#${lamp})` })).toBeDefined();
    expect(screen.getByRole("button", { name: "Build" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("in the Build view, shows everything at once, in the list's order, with no More…; playing again, More…", async () => {
    atWidth(1440);
    const { server, lamp, name, menu } = await lampName("build");
    const all = [
      "Look",
      "Examine",
      "rub a brass lamp",
      "@lock a brass lamp with <key>",
      "engrave <text> on a brass lamp",
      "@unlock a brass lamp",
      "Open in Objects",
    ];
    await userEvent.click(name);
    expect(items(menu())).toEqual(all);
    expect(within(menu()).queryByRole("menuitem", { name: MENU_MORE })).toBeNull();
    expect(within(menu()).queryByRole("group")).toBeNull();
    await userEvent.click(within(menu()).getByRole("menuitem", { name: "@unlock a brass lamp" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `@unlock #${lamp}` });

    // While a prompt is active, show the notice and Open in Objects directly.
    server.socket.emit({ type: "prompt", text: "Well?", task: "t2", from: null, owner: null });
    await screen.findByRole("region", { name: "Question" });
    await userEvent.click(name);
    expect(screen.getByText(MENU_ANSWER_FIRST)).toBeDefined();
    expect(items(menu())).toEqual(["Open in Objects"]);
    await userEvent.keyboard("{Escape}");
    server.socket.emit({ type: "prompt_end", task: "t2", reason: "answered" });
    await waitFor(() => expect(screen.queryByRole("region", { name: "Question" })).toBeNull());

    // Switching back to Play view restores More….
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(screen.getByRole("button", { name: "Build" }).getAttribute("aria-pressed")).toBe("false");
    await userEvent.click(name);
    expect(items(menu())).toEqual(PLAYING);
  });

  // More… styling is independent of viewport width and hover capability.
  it("draws More… the same at every size: under a rule, its chevron turned as it opens", async () => {
    const css = await stylesheet("Parts.module.css");
    expect(css).not.toMatch(/@media[^{]*width/);
    expect(cssMedia(css, "(hover: hover)").inside).not.toMatch(/\.(more|rest|kept)\b/);
    expect(cssRule(css, ".rest")["border-top"]).toBe("1px solid var(--rule)");
    expect(cssRule(css, ".more > svg").transform).toBe("rotate(90deg)");
    expect(cssRule(css, '.more[aria-expanded="true"] > svg').transform).toBe("rotate(-90deg)");
  });
});

describe("Console, a name's menu, its lines by name", () => {
  const lampPart = (id: number, name = "a brass lamp"): NamePart => ({ id, name, kind: "thing" });
  const ENGRAVE = "engrave <text> on a brass lamp";

  it("acts on the one tapped of two of the same name, by its number, and so does its line brought back", async () => {
    const { server, log, input, things } = await connected({ furnish: true });
    const { lamp } = things!;
    const twin = make(server, { parent: THING, name: "a brass lamp", where: "here" }).id;
    server.socket.emit({ type: "text", run: 60, ...told(lampPart(lamp), " and ", lampPart(twin), " hum.") });
    const block = await blockOf(log, "a brass lamp and a brass lamp hum.");
    const [first, second] = within(block).getAllByRole("button");
    for (const [name, id] of [
      [first, lamp],
      [second, twin],
    ] as const) {
      await userEvent.click(name);
      await userEvent.click(within(menuNamed(`a brass lamp thing #${id}`)).getByRole("menuitem", { name: "Look" }));
      expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `look #${id}` });
    }
    expect(within(log).getAllByText("› look a brass lamp")).toHaveLength(2);

    // ArrowUp recalls each command by name while keeping its bound object ID.
    expect(document.activeElement).toBe(input);
    await userEvent.keyboard("{ArrowUp}");
    expect(input.value).toBe("look a brass lamp");
    await userEvent.keyboard("{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `look #${twin}` });
    await userEvent.keyboard("{ArrowUp}{ArrowUp}{ArrowUp}");
    expect(input.value).toBe("look a brass lamp");
    await userEvent.keyboard("{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `look #${lamp}` });
  });

  it("acts on a thing named like a player, not on the player", async () => {
    const { server, log } = await connected();
    const statue = make(server, { parent: THING, name: "Merlin", where: "here" }).id;
    server.socket.emit({ type: "text", run: 61, ...told(lampPart(statue, "Merlin"), " stands by ", merlin, ".") });
    const [thing] = within(await blockOf(log, "Merlin stands by Merlin.")).getAllByRole("button");
    await userEvent.click(thing);
    await userEvent.click(within(menuNamed(`Merlin thing #${statue}`)).getByRole("menuitem", { name: "Look" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `look #${statue}` });
    await within(log).findByText("› look Merlin");
    expect(namesIn(await blockOf(log, "Merlin"))).toEqual([["Merlin", "thing", "name"]]); // Looked at the statue (thing), not the player.
  });

  it("shows a name of a command's words, or long, on one line, and sends its number all the same", async () => {
    const { server, log, input, things } = await connected({ furnish: true });
    const { lamp } = things!;
    // Display name contains parser keywords, but the sent command uses the object ID.
    const odd = "in with #5";
    server.socket.emit({ type: "text", run: 62, ...told(lampPart(lamp, odd), " hums.") });
    await userEvent.click(within(await blockOf(log, `${odd} hums.`)).getByRole("button"));
    const menu = menuNamed(`${odd} thing #${lamp}`);
    expect(items(menu)).toEqual(["Look", `rub ${odd}`, `engrave <text> on ${odd}`, MENU_MORE]);
    await userEvent.click(within(menu).getByRole("menuitem", { name: `engrave <text> on ${odd}` }));
    expect(input.value).toBe(`engrave  on ${odd}`);
    await userEvent.keyboard("with care{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `engrave with care on #${lamp}` });
    await within(log).findByText(`› engrave with care on ${odd}`);

    // Multi-line/overlong name: menu items collapse whitespace and truncate it, while the header keeps the full name.
    const long = `  a lamp\n  with   a name ${"x".repeat(100)}  `;
    const shown = `a lamp with a name ${"x".repeat(58)}...`;
    server.socket.emit({ type: "text", run: 63, ...told("You see", lampPart(lamp, long), ".") });
    await userEvent.click(within(await blockOf(log, `You see${long}.`)).getByRole("button"));
    const longMenu = menuNamed(new RegExp(`thing #${lamp}$`));
    const head = document.getElementById(longMenu.getAttribute("aria-labelledby")!)!;
    expect(head.querySelector(`.${styles.mark}`)?.textContent).toBe(long);
    expect(items(longMenu)).toEqual(["Look", `rub ${shown}`, `engrave <text> on ${shown}`, MENU_MORE]);
    await userEvent.click(within(longMenu).getByRole("menuitem", { name: "Look" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `look #${lamp}` });
    await within(log).findByText(`› look ${shown}`);
  });

  it("sends the number of a thing gone since its name was tapped, answered as any number is", async () => {
    const { server, log, input, things } = await connected({ furnish: true });
    const { lamp } = things!;
    server.socket.emit({ type: "text", run: 64, ...told(lampPart(lamp), " hums.") });
    const name = within(await blockOf(log, "a brass lamp hums.")).getByRole("button");
    await userEvent.click(name);
    await userEvent.click(within(menuNamed(/^a brass lamp/)).getByRole("menuitem", { name: ENGRAVE }));
    expect(server.handle("DELETE", new URL(`http://mock/api/objects/${lamp}`), undefined)).toEqual([204]);
    await userEvent.keyboard("hi{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `engrave hi on #${lamp}` });
    await within(log).findByText("› engrave hi on a brass lamp");
    await userEvent.click(name);
    await userEvent.click(within(menuNamed(/^a brass lamp/)).getByRole("menuitem", { name: "Look" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `look #${lamp}` });
    await within(log).findByText(`I see no "#${lamp}" here.`); // Matches a manually typed `look #${lamp}`.
    await userEvent.type(input, `look #${lamp}{Enter}`);
    await waitFor(() => expect(within(log).getAllByText(`I see no "#${lamp}" here.`)).toHaveLength(2));
  });

  it("copies the transcript's echo of a line the menu sent as the player read it", async () => {
    const { server, log, things } = await connected({ furnish: true });
    const { lamp } = things!;
    server.socket.emit({ type: "text", run: 65, ...told(lampPart(lamp), " hums.") });
    await userEvent.click(within(await blockOf(log, "a brass lamp hums.")).getByRole("button"));
    await userEvent.click(within(menuNamed(/^a brass lamp/)).getByRole("menuitem", { name: "rub a brass lamp" }));
    const echo = await within(log).findByText("› rub a brass lamp");
    expect(echo.querySelector("[data-part]")).toBeNull(); // Echoed commands render as plain text without object marks.
    const selection = window.getSelection()!;
    selection.removeAllRanges();
    const range = document.createRange();
    range.selectNodeContents(echo);
    selection.addRange(range);
    const setData = vi.fn();
    expect(fireEvent.copy(echo, { clipboardData: { setData } })).toBe(true); // Default browser copy is not intercepted.
    expect(setData).not.toHaveBeenCalled();
    expect(selection.toString()).toBe("› rub a brass lamp");
    selection.removeAllRanges();
  });

  it("sends a line held by the terms' gate, once it lifts, with the number its name stands for", async () => {
    const { server, log, input, things } = await connected({ furnish: true });
    const { lamp } = things!;
    server.socket.emit({ type: "text", run: 66, ...told(lampPart(lamp), " hums.") });
    await userEvent.click(within(await blockOf(log, "a brass lamp hums.")).getByRole("button"));
    await userEvent.click(within(menuNamed(/^a brass lamp/)).getByRole("menuitem", { name: ENGRAVE }));
    server.socket.emit({ type: "system", kind: "accept_terms", text: "The terms have changed." });
    await screen.findByRole("region", { name: "Accept the terms" });
    expect(input.value).toBe("engrave  on a brass lamp");
    // Held until /api/me confirms no terms are pending, then sent with the bound object ID.
    await userEvent.type(input, "hi{Enter}", { initialSelectionStart: 8, initialSelectionEnd: 8 });
    await waitFor(() => expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `engrave hi on #${lamp}` }));
    await within(log).findByText("› engrave hi on a brass lamp");
  });
});

describe("Console, names by the keyboard", () => {
  it("makes a block one tab stop, the arrow keys going from name to name, and Enter or Space opening the menu", async () => {
    const { server, log } = await connected();
    const third: NamePart = { id: FIRST_ROOM, name: "The First Room", kind: "room" };
    server.socket.emit({ type: "text", run: 51, ...told(merlin, " drops ", rock, " in ", third, ".") });
    const block = await blockOf(log, "Merlin drops a grey rock in The First Room.");
    const [a, b, c] = within(block).getAllByRole("button");
    const stops = () => [a, b, c].map((n) => n.tabIndex);
    expect(stops()).toEqual([0, -1, -1]);
    expect(c.dataset.part).toBe("room");

    a.focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(b);
    expect(stops()).toEqual([-1, 0, -1]); // Roving tabindex tracks focus.
    await userEvent.keyboard("{ArrowDown}{ArrowDown}"); // Clamps at the last item.
    expect(document.activeElement).toBe(c);
    await userEvent.keyboard("{ArrowLeft}");
    expect(document.activeElement).toBe(b);
    await userEvent.keyboard("{Home}");
    expect(document.activeElement).toBe(a);
    await userEvent.keyboard("{End}{ArrowUp}");
    expect(document.activeElement).toBe(b);

    // Enter opens the menu on its first item; arrow keys wrap around; Escape returns focus to the name.
    await userEvent.keyboard("{Enter}");
    const menu = menuNamed(`a grey rock thing #${ROCK}`);
    const [look, more] = within(menu).getAllByRole("menuitem");
    expect(document.activeElement).toBe(look);
    await userEvent.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(more);
    await userEvent.keyboard("{ArrowUp}{ArrowUp}");
    expect(document.activeElement).toBe(more); // Wraps around.
    await userEvent.keyboard("{Home}");
    expect(document.activeElement).toBe(look);
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(b);

    // Space also opens the menu, and Tab closes it while returning focus to the name.
    await userEvent.keyboard(" ");
    expect(menuNamed(`a grey rock thing #${ROCK}`)).toBeDefined();
    await userEvent.tab();
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(b);
    // Pressing Enter on a focused menu item runs it.
    await userEvent.keyboard("{Enter}{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `look #${ROCK}` });
  });
});

describe("Console, copying names", () => {
  it("copies a block as its plain text, each name and link as its words, with no mark and no dot", async () => {
    const { server, log } = await connected();
    const lamp: NamePart = { id: ROCK, name: "a grey rock", kind: "thing", words: "The stone" };
    server.socket.emit({ type: "text", run: 52, ...told(merlin, " points at ", lamp, ".") });
    const block = await blockOf(log, "Merlin points at The stone.");
    const selection = window.getSelection()!;
    selection.removeAllRanges();
    const range = document.createRange();
    range.selectNodeContents(block);
    selection.addRange(range);
    const setData = vi.fn();
    const copied = fireEvent.copy(block, { clipboardData: { setData } });
    expect(copied).toBe(false); // Custom copy handler prevents default HTML copy and writes plain text.
    expect(setData.mock.calls).toEqual([["text/plain", "Merlin points at The stone."]]);

    // Plain selections without object marks use default browser copy.
    server.socket.emit({ type: "text", run: 53, text: "A plain line." });
    const plain = await blockOf(log, "A plain line.");
    selection.removeAllRanges();
    const other = document.createRange();
    other.selectNodeContents(plain);
    selection.addRange(other);
    const untouched = vi.fn();
    expect(fireEvent.copy(plain, { clipboardData: { setData: untouched } })).toBe(true);
    expect(untouched).not.toHaveBeenCalled();
    selection.removeAllRanges();
  });
});

describe("the mock's lines with parts", () => {
  it("marks the names of a look's You see, sent as text", async () => {
    const { log, input } = await connected({ roomEvents: false });
    await userEvent.type(input, "look{Enter}");
    const block = await blockOf(log, "You see Merlin, a grey rock here.");
    expect(namesIn(block)).toEqual([
      ["Merlin", "player", "name"],
      ["a grey rock", "thing", "name"],
    ]);
  });

  it("marks another player's say, with whose it is, and a thing named like a player as a thing", async () => {
    const { server, log, input, things } = await connected({ furnish: true });
    server.sayBy(MERLIN, "meet me by the rock");
    const said = await blockOf(log, 'via Merlin: Merlin says, "meet me by the rock"');
    expect(namesIn(said)).toEqual([["Merlin", "player", "name"]]);
    await userEvent.type(input, "say hello{Enter}");
    const name = server.objects.get(things!.chatterbox)!.name;
    const answered = await blockOf(log, `You say, "hello"\n${name} says, "Hello to you too."`);
    expect(namesIn(answered)).toEqual([[name, "thing", "name"]]);
  });

  it("marks what a look at a person shows: them, and what they carry", async () => {
    const { server, log, input, things } = await connected({ furnish: true });
    server.objects.get(things!.key)!.location = MERLIN;
    await userEvent.type(input, "look merlin{Enter}");
    const block = await blockOf(log, "Merlin\nCarrying:\n  a silver key");
    expect(namesIn(block)).toEqual([
      ["Merlin", "player", "name"],
      ["a silver key", "thing", "name"],
    ]);
    await userEvent.type(input, "look unicorn{Enter}");
    expect(await within(log).findByText('I see no "unicorn" here.')).toBeDefined();
  });

  it("marks a description kept as a Text: an object with a capital, a link, and one gone as its number", async () => {
    const { server, log, input } = await connected();
    const kept: Value[] = [
      { obj: { __obj__: ROCK }, capital: true },
      " sits by ",
      { __obj__: 999 },
      ", and ",
      { obj: { __obj__: MERLIN }, words: "the wizard" },
      " by ",
      { __obj__: MERLIN },
      ".",
    ];
    const description = { value: { __text__: kept }, owner: MERLIN, perms: "r", defines: false };
    server.objects.get(ROCK)!.props.description = description;
    await userEvent.type(input, "look rock{Enter}");
    const block = await blockOf(log, "a grey rock\nA grey rock sits by #999, and the wizard by Merlin.");
    expect(namesIn(block)).toEqual([
      ["a grey rock", "thing", "name"],
      ["A grey rock", "thing", "name"],
      ["the wizard", "player", "link"],
      ["Merlin", "player", "name"],
    ]);
  });
});

describe("thingCommands", () => {
  const on = (id: number, ...patterns: string[]): OfferedCommand[] =>
    patterns.map((pattern) => ({ pattern, object: { id, name: "x" }, scope: "room", description: "" }));

  it("shows the thing by its name, which stands for its number, the command word in full, and no word left out", () => {
    const commands = [
      ...on(12, "rub <this>", "l*ook [behind|under] <this>", "put <thing> in|into <this>", "wave"),
      ...on(13, "rub <this>"),
      ...on(12, "write <text...> on <this>", "@lock <this> with <key>", "rub <this>", "<this>"),
    ];
    const lamp = (start: number) => [{ start, end: start + "brass lamp".length, id: 12 }];
    expect(thingCommands(commands, 12, "brass lamp")).toEqual([
      { shown: "rub brass lamp", line: { text: "rub brass lamp", names: lamp(4) }, caret: null },
      { shown: "look brass lamp", line: { text: "look brass lamp", names: lamp(5) }, caret: null },
      { shown: "put <thing> in brass lamp", line: { text: "put  in brass lamp", names: lamp(8) }, caret: 4 },
      { shown: "write <text> on brass lamp", line: { text: "write  on brass lamp", names: lamp(10) }, caret: 6 },
      { shown: "@lock brass lamp with <key>", line: { text: "@lock brass lamp with ", names: lamp(6) }, caret: 22 },
    ]);
    expect(thingCommands(commands, 99, "brass lamp")).toEqual([]);
    // Each line substitutes the object ID for the display name when sent.
    expect(thingCommands(commands, 12, "brass lamp").map((c) => lineSent(c.line))).toEqual([
      "rub #12",
      "look #12",
      "put  in #12",
      "write  on #12",
      "@lock #12 with ",
    ]);
    const pet = { shown: "pet Rex", line: { text: "pet Rex", names: [{ start: 4, end: 7, id: PET }] }, caret: null };
    expect(thingCommands(on(PET, "pet <this>"), PET, "Rex")).toEqual([pet]);
  });

  it("makes nothing of a thing a test puts in the room without commands", async () => {
    const { server, log } = await connected();
    const thing = make(server, { parent: 4, name: "a plain box", where: "here" });
    server.socket.emit({ type: "text", run: 54, ...told({ id: thing.id, name: "a plain box", kind: "thing" }, ".") });
    await userEvent.click(within(await blockOf(log, "a plain box.")).getByRole("button"));
    await waitFor(() => expect(items(menuNamed(/^a plain box/))).toEqual(["Look", MENU_MORE]));
  });
});
