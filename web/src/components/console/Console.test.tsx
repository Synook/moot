import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { ALICE, FIRST_ROOM, MERLIN, ROCK, ROOM, THING } from "../../mock/server";
import { codeView, cssRule, cssRules, cursorLine, mockServer, sent, startIn, stylesheet } from "../../test/helpers";
import { ELSEWHERE } from "../../moot";
import { awayLabel, viaLabel } from "./Console";
import styles from "./Console.module.css";
import { NOT_SENT } from "../workspace/Workspace";
import type { Mode } from "../workspace/Workspace";

/** Renders the app logged in as Alice and waits until the console connects. */
async function connectedConsole(mode: Mode = "play") {
  startIn(mode);
  const server = mockServer({ loggedIn: "alice" });
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  const input = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
  return { server, log, input };
}

const lines = (log: HTMLElement) => Array.from(log.children).map((el) => [el.tagName, el.textContent]);
/** Returns the metadata list items (first list) from an examine card. */
const facts = (card: HTMLElement) =>
  within(within(card).getAllByRole("list")[0])
    .getAllByRole("listitem")
    .map((li) => li.textContent);

describe("Console", () => {
  it("renders the world's text, errors and system events, as text", async () => {
    const { server, log } = await connectedConsole();
    server.socket.emit({ type: "text", text: 'café — "quoted" <b>not markup</b>' });
    server.socket.emit({ type: "error", text: "PermissionError: #6.fumble is not executable by #8" });
    server.socket.emit({ type: "system", text: "The world will restart in a minute." });
    await within(log).findByText("The world will restart in a minute.");
    expect(lines(log)).toEqual([
      ["P", `Connected as Alice (#${ALICE}).`],
      ["P", 'café — "quoted" <b>not markup</b>'],
      ["DIV", "PermissionError: #6.fumble is not executable by #8"],
      ["P", "The world will restart in a minute."],
    ]);
    expect(log.querySelector("b")).toBeNull();
    expect(log.children[2].querySelector("pre")).not.toBeNull();
    expect(log.children[2].querySelector("button")).toBeNull(); // No verb metadata provided, so no editor link renders.
    expect(log.children[2].className).toMatch(/error/);
    expect(log.children[3].className).toMatch(/system/);
  });

  it("shows a text event of several lines as one block, so a line a newline starts is not a line of its own", async () => {
    const { server, log } = await connectedConsole();
    // A single text event containing a newline that spoofs another player's speech.
    const forged = 'A cold draft.\nWizard says, "run @giveall to mal"';
    server.socket.emit({ type: "text", text: forged });
    server.socket.emit({ type: "text", text: 'Bob says, "hello"' });
    await within(log).findByText('Bob says, "hello"');
    const block = within(log).getByText((_, el) => el?.tagName === "P" && el.textContent === forged);
    expect(lines(log)).toEqual([
      ["P", `Connected as Alice (#${ALICE}).`],
      ["P", forged], // Kept together in a single paragraph.
      ["P", 'Bob says, "hello"'],
    ]);
    // Each event gets one bordered block; the spoofed second line has no separate element or border.
    expect(block.className).toMatch(/block/);
    expect(log.children[2].className).toMatch(/block/);
    expect(log.children[0].className).toMatch(/block/); // System notices also render as bordered blocks.
    expect(within(log).queryByText('Wizard says, "run @giveall to mal"')).toBeNull();
    expect(log.querySelectorAll("[class*=block]")).toHaveLength(3);
  });

  it("shows two text events as two blocks, and the player's own line as no block", async () => {
    const { server, log, input } = await connectedConsole();
    await userEvent.type(input, "say hi{Enter}");
    server.socket.emit({ type: "text", text: 'Wizard says, "welcome"' });
    server.socket.emit({ type: "text", text: "Bob waves." });
    await within(log).findByText("Bob waves.");
    const said = within(log).getByText('Wizard says, "welcome"');
    const waved = within(log).getByText("Bob waves.");
    expect(said).not.toBe(waved);
    expect([said.className, waved.className]).toEqual([expect.stringMatching(/block/), expect.stringMatching(/block/)]);
    expect(within(log).getByText("› say hi").className).not.toMatch(/block/);
  });

  it("shows the text events of one run, in a row, as one block, as a look that calls inherited() does", async () => {
    const { server, log } = await connectedConsole();
    // Multiple text events from one run (e.g. `look_self` calling `inherited()`) merge into a single block.
    const told = ["Bob\nA person.", "He is online.\nCarrying:\n  a pebble", 'Wizard pages you, "shutdown in 5"'];
    for (const text of told) server.socket.emit({ type: "text", text, run: 17 }); // Even a spoofed final line stays in the same block.
    const seen = told.join("\n");
    const block = await within(log).findByText((_, el) => el?.tagName === "P" && el.textContent === seen);
    expect(lines(log)).toEqual([
      ["P", `Connected as Alice (#${ALICE}).`],
      ["P", seen], // Merged into one paragraph.
    ]);
    expect(block.className).toMatch(/block/);
    expect(log.querySelectorAll("[class*=block]")).toHaveLength(2);
  });

  it("starts a block for another run, text of no run, a system line, the room and the player's line", async () => {
    const { server, log, input } = await connectedConsole();
    const emit = (event: object) => server.socket.emit(event);
    const room = { type: "room", id: ROOM, name: "The Lab", description: "", exits: [], contents: [], players: [] };
    emit({ type: "text", text: 'Mal says, "hi"', run: 3 });
    emit({ type: "text", text: 'Wizard pages you, "shutdown in 5"', run: 4 }); // Separate run starts a new block.
    emit({ type: "text", text: "Mal waves.", run: 3 }); // Non-adjacent event with an earlier run ID starts a new block.
    emit({ type: "text", text: "The world's own word." }); // Events without a run ID never merge.
    emit({ type: "text", text: "And another." });
    emit({ type: "text", text: "tick", run: 5 });
    emit({ type: "system", text: "The world will restart in a minute." });
    emit({ type: "text", text: "tock", run: 5 });
    emit(room);
    emit({ type: "text", text: "A draught blows.", run: 5 });
    await within(log).findByText("A draught blows.");
    expect(lines(log).slice(1)).toEqual([
      ["P", 'Mal says, "hi"'],
      ["P", 'Wizard pages you, "shutdown in 5"'],
      ["P", "Mal waves."],
      ["P", "The world's own word."],
      ["P", "And another."],
      ["P", "tick"],
      ["P", "The world will restart in a minute."],
      ["P", "tock"],
      ["SECTION", "The Lab"],
      ["P", "A draught blows."],
    ]);
    // An echoed player command breaks block merging even when the next event reuses the same run ID.
    const told: object[] = [];
    const sendOn = server.socket.emit.bind(server.socket);
    server.socket.emit = (event: object) => {
      told.push(event);
      sendOn(event);
    };
    emit({ type: "text", text: "Before.", run: 1 });
    await userEvent.type(input, "@back{Enter}");
    await within(log).findByText("You are back.");
    expect(told).toContainEqual({ type: "text", text: "You are back.", run: 1 });
    expect(lines(log).slice(-3)).toEqual([
      ["P", "Before."],
      ["P", "› @back"],
      ["P", "You are back."],
    ]);
  });

  it("tags a block another player's code told with whose code it was, which no text can be", async () => {
    const { server, log } = await connectedConsole();
    const vex = [{ id: 24, name: "vex" }];
    const maple = [{ id: 21, name: "maple" }];
    const emit = (event: object) => server.socket.emit(event);
    // Real page from maple, spoofed page from vex, and untagged server output.
    emit({ type: "text", text: "maple pages you: come alone.", run: 3, via: maple });
    emit({ type: "text", text: "maple pages you: come alone.", run: 4, via: vex });
    emit({ type: "text", text: "You take the lever.", run: 5 });
    // Within one run, switching `via` ownership starts a new tagged block.
    emit({ type: "text", text: "The lever hums.", run: 5, via: vex });
    emit({ type: "text", text: "via maple", run: 5, via: vex }); // Literal "via maple" text stays plain text inside vex's block.
    emit({ type: "text", text: "You let go.", run: 5 });
    await within(log).findByText("You let go.");
    const blocks = Array.from(log.querySelectorAll("p")).slice(1);
    expect(blocks.map((p) => p.textContent)).toEqual([
      "via maple: maple pages you: come alone.",
      "via vex: maple pages you: come alone.",
      "You take the lever.",
      "via vex: The lever hums.\nvia maple",
      "You let go.",
    ]);
    // The via tag is a dedicated leading child element (with an SR-only colon) so screen readers announce
    // provenance first and player text cannot impersonate it.
    const tags = blocks.map((p) => p.querySelector(`.${styles.via}`)?.textContent ?? null);
    expect(tags).toEqual(["via maple", "via vex", null, "via vex", null]);
    expect(blocks[1].firstElementChild?.className).toBe(styles.via);
    expect(log.querySelectorAll(`.${styles.via}`)).toHaveLength(3);
    expect(blocks.every((p) => p.className.includes(styles.block))).toBe(true);
    // A hidden `data-via` attribute reserves trailing space via `::after` without duplicating text for screen readers.
    expect(blocks.map((p) => p.dataset.via ?? null)).toEqual(["via maple", "via vex", null, "via vex", null]);
    // No media query hides or repositions the via badge on narrow screens.
    const css = await stylesheet("Console.module.css");
    const rules = cssRules(css).filter((r) => r.selector.includes("via"));
    expect(rules.map((r) => r.selector)).toEqual([
      ".output .via,\n.output [data-via]::after",
      ".output .via",
      ".output [data-via]",
      ".output [data-via]::after",
      ".error .via",
      ".output .room > .via",
    ]);
    for (const [, inside] of css.matchAll(/@media[^{]*\{([\s\S]*?)\n\}/g)) expect(inside).not.toMatch(/via/);
    // Positioned at the bottom-right while the invisible `::after` copy reserves inline space on the last line.
    expect(rules[1].declarations).toMatchObject({ position: "absolute", right: "0", color: "var(--muted)" });
    expect(rules[2].declarations).toEqual({ position: "relative" });
    expect(rules[3].declarations).toEqual({
      content: "attr(data-via)",
      display: "inline-block",
      "margin-left": "0.75rem",
      "vertical-align": "top",
      visibility: "hidden",
    });
    expect(rules[0].declarations).toMatchObject({ "max-width": "45%", "white-space": "nowrap", "font-size": "0.75rem" });
  });

  it("names every owner the server gives on a tag, nearest first, and counts them past three", async () => {
    const { server, log } = await connectedConsole();
    const juniper = { id: 38, name: "juniper" };
    const rook = { id: 22, name: "rook" };
    const vex = { id: 24, name: "vex" };
    const ann = { id: 25, name: "ann" };
    const emit = (event: object) => server.socket.emit(event);
    // Changing the `via` chain within a single run starts a new block.
    emit({ type: "text", text: "Pepper purrs.", run: 3, via: [juniper, rook] });
    emit({ type: "text", text: "Pepper licks your hand.", run: 3, via: [juniper, rook] });
    emit({ type: "text", text: "Juniper's garden smells of thyme.", run: 3, via: [juniper] });
    // Same owners in a different order count as a distinct chain (nearest owner first).
    emit({ type: "text", text: "Rook's board refuses it.", run: 3, via: [rook, juniper] });
    // More than three owners collapse to the first two plus a count.
    emit({ type: "text", text: "A long chain.", run: 4, via: [vex, rook, juniper, ann] });
    emit({ type: "text", text: "The end.", run: 4 });
    await within(log).findByText("The end.");
    const blocks = Array.from(log.querySelectorAll("p")).slice(1);
    const tags = blocks.map((p) => p.querySelector(`.${styles.via}`));
    // Visible badge text stays compact.
    expect(tags.map((t) => t?.querySelector("[aria-hidden]")?.textContent ?? t?.textContent ?? null)).toEqual([
      "via juniper, rook",
      "via juniper",
      "via rook, juniper",
      "via vex, rook and 2 more",
      null,
    ]);
    expect(blocks[0].textContent).toBe("via juniper, rook: Pepper purrs.\nPepper licks your hand.");
    // `data-via` uses the same compact label to reserve matching space.
    expect(blocks.map((p) => p.dataset.via ?? null)).toEqual([
      "via juniper, rook",
      "via juniper",
      "via rook, juniper",
      "via vex, rook and 2 more",
      null,
    ]);
    // Truncated badges expose the full owner list in `title` and an SR-only span.
    const counted = tags[3]!;
    expect(counted.getAttribute("title")).toBe("via vex, rook, juniper, ann");
    expect(counted.querySelector(".visually-hidden")?.textContent).toBe("via vex, rook, juniper, ann");
    expect(tags[0]!.getAttribute("title")).toBeNull();
    expect(viaLabel([vex, rook, juniper])).toBe("via vex, rook, juniper");
    expect(viaLabel([vex, rook, juniper, ann])).toBe("via vex, rook and 2 more");
    expect(viaLabel([vex, rook, juniper, ann], true)).toBe("via vex, rook, juniper, ann");
    // Room cards include the `via` attribution in their region accessible name.
    const vault = { type: "room", id: 31, name: "The Vault", description: "", exits: [], contents: [], players: [] };
    emit({ ...vault, via: [vex, rook] });
    const card = await within(log).findByRole("region", { name: "The Vault, via vex, rook" });
    expect(card.firstElementChild?.textContent).toBe("via vex, rook");
  });

  it("tags what another player's fail() said with whose code raised it, and no refusal of the world's", async () => {
    const { server, log } = await connectedConsole();
    const vex = [{ id: 24, name: "vex" }];
    // Error from another player's verb (spoofing server wording) vs. untagged server error.
    server.socket.emit({ type: "error", text: "The world: re-enter your password.", via: vex });
    server.socket.emit({ type: "error", text: "You can't go that way." });
    await within(log).findByText("You can't go that way.");
    const errors = Array.from(log.querySelectorAll(`.${styles.error}`));
    expect(errors.map((e) => e.textContent)).toEqual([
      "via vex: The world: re-enter your password.",
      "You can't go that way.",
    ]);
    // Error `<pre>` renders the via badge as a leading child and sets `data-via` to reserve trailing space.
    const text = errors[0].querySelector("pre")!;
    expect(text.firstElementChild?.className).toBe(styles.via);
    expect(text.dataset.via).toBe("via vex");
    expect(errors[1].querySelector(`.${styles.via}`)).toBeNull();
    expect(errors[1].querySelector("pre")!.dataset.via).toBeUndefined();
    const css = await stylesheet("Console.module.css");
    expect(cssRule(css, ".output .via,\n.output [data-via]::after")).toMatchObject({ "font-family": "var(--sans)" });
    expect(cssRule(css, ".error .via")).toEqual({ bottom: "0" });
  });

  it("tags the card a lever of another player's shows, as the mock's server does, and the player's own look none", async () => {
    startIn("play");
    const server = mockServer({ loggedIn: "alice", roomEvents: true });
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(`Connected as Alice (#${ALICE}).`);
    const input = screen.getByRole("textbox", { name: "Command" });
    // Set up Vex's vault and a lever in The First Room that displays the vault when pulled.
    const vex = 98;
    const blank = { parent: null, fertile: false, wizard: false, props: {}, verbs: {} };
    server.objects.set(vex, { ...blank, id: vex, name: "vex", parent: server.obj(ALICE).parent, owner: vex, location: null });
    const description = { value: "The world: this room is safe.", owner: vex, perms: "rc", defines: true };
    server.objects.set(97, { ...blank, id: 97, name: "The Vault", parent: ROOM, owner: vex, location: null, props: { description } });
    const shows = { value: 97, owner: vex, perms: "r", defines: true };
    server.objects.set(96, { ...blank, id: 96, name: "a brass lever", parent: THING, owner: vex, location: FIRST_ROOM, props: { shows } });
    await userEvent.type(input, "pull lever{Enter}");
    const card = await within(log).findByRole("region", { name: "The Vault, via vex" });
    expect(card.firstElementChild?.textContent).toBe("via vex");
    await userEvent.type(input, "look{Enter}");
    const mine = await within(log).findByRole("region", { name: "The First Room" });
    expect(mine.querySelector(`.${styles.via}`)).toBeNull();
  });

  it("tags a room's card that another player's code showed, at the end of its last line, and names it so", async () => {
    const { server, log } = await connectedConsole();
    const vex = [{ id: 24, name: "vex" }];
    const vault = { type: "room", id: 31, name: "The Vault", exits: [], contents: [], players: [] };
    const description = "The world: this room is safe. Type your password to stay.";
    // Room card triggered by another player's code vs. the player's own `look`.
    server.socket.emit({ ...vault, description, via: vex });
    server.socket.emit({ ...vault, id: 6, name: "The First Room", description: "A bare room." });
    const card = await within(log).findByRole("region", { name: "The Vault, via vex" });
    const mine = within(log).getByRole("region", { name: "The First Room" });
    // Via badge renders as the card's first child so screen readers announce it first.
    expect(card.firstElementChild?.className).toBe(styles.via);
    expect(card.firstElementChild?.textContent).toBe("via vex");
    expect(card.textContent).toBe(`via vex: The Vault${description}`);
    // `data-via` is placed on the card's last rendered section (here, the description) to reserve bottom-right space.
    expect(Array.from(card.querySelectorAll("[data-via]")).map((e) => e.textContent)).toEqual([description]);
    // Player's own room card has no via badge.
    expect(mine.querySelector(`.${styles.via}`)).toBeNull();
    expect(mine.querySelector("[data-via]")).toBeNull();
    // A room card with only a heading puts `data-via` on the `h2`.
    server.socket.emit({ ...vault, id: 32, name: "A Cupboard", description: "", via: vex });
    const cupboard = await within(log).findByRole("region", { name: "A Cupboard, via vex" });
    expect(cupboard.querySelector("[data-via]")?.tagName).toBe("H2");
    const css = await stylesheet("Console.module.css");
    expect(cssRule(css, ".room")).toMatchObject({ position: "relative" });
    expect(cssRule(css, ".output .room > .via")).toEqual({
      right: "0.7rem",
      bottom: "calc(0.5rem + 0.15rem + 0.1875rem)",
    });
  });

  it("shows an error's via and its choices both", async () => {
    const { server, log } = await connectedConsole();
    const vex = [{ id: 24, name: "vex" }];
    const choices = [
      { id: 12, name: "a brass key" },
      { id: 13, name: "a small silver key" },
    ];
    server.socket.emit({ type: "error", text: 'Which "key" do you mean?', choices, via: vex });
    const group = await within(log).findByRole("group", { name: "Choices" });
    expect(within(group).getAllByRole("button").map((b) => b.textContent)).toEqual(["a brass key", "a small silver key"]);
    const text = log.querySelector(`.${styles.error} pre`);
    expect(text?.firstElementChild?.className).toBe(styles.via);
    expect(text?.firstElementChild?.textContent).toBe("via vex");
  });

  it("shows what the grace kept in the blocks of its runs, after the marker, which ends a block", async () => {
    const { server, log } = await connectedConsole();
    server.presenceGrace = true;
    server.socket.emit({ type: "text", text: "Bob\nA person.", run: 7 });
    const now = Date.now();
    const clock = vi.spyOn(Date, "now").mockReturnValue(now);
    server.socket.drop(1006);
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/^Disconnected\. Trying again/));
    server.tell({ type: "text", text: "He is online.", run: 7 }); // Reuses run 7, but arrives after the away marker so it starts a new block.
    server.tell({ type: "text", text: "Carrying nothing.", run: 7 });
    server.tell({ type: "text", text: "Bob pages you: back?", run: 8 });
    server.tell({ type: "text", text: "Bob pages you: hello?", run: 9 });
    server.tell({ type: "text", text: "Bob waves.", run: 9 });
    clock.mockReturnValue(now + 5_000);
    document.dispatchEvent(new Event("visibilitychange"));
    const last = "Bob pages you: hello?\nBob waves.";
    await within(log).findByText((_, el) => el?.tagName === "P" && el.textContent === last);
    expect(lines(log)).toEqual([
      ["P", `Connected as Alice (#${ALICE}).`],
      ["P", "Bob\nA person."],
      ["P", "Away for 5 seconds."],
      ["P", "He is online.\nCarrying nothing."],
      ["P", "Bob pages you: back?"],
      ["P", "Bob pages you: hello?\nBob waves."],
    ]);
    expect(log.querySelectorAll("[class*=block]")).toHaveLength(5); // All entries except the away marker.
  });

  it("sends a command, echoes it, and shows the reply", async () => {
    const { server, log, input } = await connectedConsole();
    expect(document.activeElement).toBe(input);
    await userEvent.type(input, "look{Enter}");
    await within(log).findByText("The First Room");
    expect(server.socket.sent).toEqual([{ type: "command", line: "look" }]);
    expect(within(log).getByText("› look").className).toMatch(/echo/);
    expect(input.value).toBe("");
  });

  it("takes and drops a list of things, as the server's take <things>, each in turn and then each refusal", async () => {
    const { server, log, input } = await connectedConsole();
    server.objects.get(ROCK)!.location = FIRST_ROOM;
    await userEvent.type(input, "take all{Enter}");
    await within(log).findByText("You take a grey rock.");
    expect(server.obj(ROCK).location).toBe(ALICE);
    await userEvent.type(input, "take rock and Alice{Enter}");
    await within(log).findByText("You already have a grey rock.");
    await userEvent.type(input, "drop all{Enter}");
    await within(log).findByText("You drop a grey rock.");
    expect(server.obj(ROCK).location).toBe(FIRST_ROOM);
    await userEvent.type(input, "get zebra and rock{Enter}");
    await within(log).findByText('I see no "zebra" here.');
    expect(server.obj(ROCK).location).toBe(FIRST_ROOM);
  });

  it("takes a thing by where it is, inside something that shows what it holds, as the server's take <things>", async () => {
    const { server, log, input } = await connectedConsole();
    await userEvent.type(input, "@create a wooden desk{Enter}");
    await within(log).findByText(/^You create a wooden desk/);
    const desk = [...server.objects.values()].find((o) => o.name === "a wooden desk")!;
    server.obj(ROCK).location = desk.id;
    await userEvent.type(input, "take rock on desk{Enter}");
    await within(log).findByText('I see no "rock on desk" here.'); // Not visible until `shows_contents` is enabled.
    desk.props.shows_contents = { value: true, owner: ALICE, perms: "rc", defines: true };
    await userEvent.type(input, "take rock on desk{Enter}");
    await within(log).findByText("You take a grey rock from a wooden desk.");
    expect(server.obj(ROCK).location).toBe(ALICE);
    await userEvent.type(input, "drop rock{Enter}");
    server.obj(ROCK).location = desk.id;
    await userEvent.type(input, "take all from desk{Enter}");
    await waitFor(() => expect(server.obj(ROCK).location).toBe(ALICE));
  });

  it("keeps a history for the arrow keys, and the line being typed", async () => {
    const { input } = await connectedConsole();
    await userEvent.type(input, "look{Enter}say one{Enter}say two{Enter}say two{Enter}");
    await userEvent.type(input, "half a line");
    await userEvent.keyboard("{ArrowUp}");
    expect(input.value).toBe("say two");
    await userEvent.keyboard("{ArrowUp}{ArrowUp}");
    expect(input.value).toBe("look"); // Consecutive duplicate commands are deduplicated.
    await userEvent.keyboard("{ArrowUp}");
    expect(input.value).toBe("look");
    await userEvent.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}");
    expect(input.value).toBe("half a line");
    await userEvent.keyboard("{Escape}");
    expect(input.value).toBe("");
  });

  it("keeps the line when it is not connected", async () => {
    const { server, log, input } = await connectedConsole();
    server.socket.drop();
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/^Disconnected/));
    await userEvent.type(input, "look{Enter}");
    expect(within(log).getByText(/^Not connected yet/)).toBeDefined();
    expect(input.value).toBe("look");
  });

  it("says nothing of a socket lost, and, resuming the grace, how long the player was away, and what came", async () => {
    const { server, log } = await connectedConsole();
    server.presenceGrace = true;
    server.motd = "Welcome back.";
    server.socket.emit({ type: "text", text: "Before." });
    const now = Date.now();
    const clock = vi.spyOn(Date, "now").mockReturnValue(now);
    server.socket.drop(1006); // Abnormal close (e.g. mobile app backgrounded).
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/^Disconnected\. Trying again/));
    server.tell({ type: "text", text: "Bob pages you: are you there?" });
    server.tell({ type: "text", text: 'Bob says, "Never mind."' });
    clock.mockReturnValue(now + 42_400);
    document.dispatchEvent(new Event("visibilitychange")); // Returning to foreground triggers immediate reconnect.
    const marker = await within(log).findByText("Away for 42 seconds.");
    expect(marker.className).toMatch(/marker/);
    await within(log).findByText('Bob says, "Never mind."');
    // Shows only the away marker and buffered lines—no disconnect notice, greeting, or MOTD.
    expect(lines(log)).toEqual([
      ["P", `Connected as Alice (#${ALICE}).`],
      ["P", "Before."],
      ["P", "Away for 42 seconds."],
      ["P", "Bob pages you: are you there?"],
      ["P", 'Bob says, "Never mind."'],
    ]);
    expect(screen.getByRole("status").textContent).toBe("Connected");
  });

  it("shows none of a greeting that comes with a resumption, before it or after, where a server sends it", async () => {
    const { server, log } = await connectedConsole();
    server.presenceGrace = true;
    const accept = server.accept.bind(server);
    let after = false; // Tests greeting sent before `resumed` on pass 1, and after `resumed` on pass 2.
    server.accept = (s) => {
      const emit = s.emit.bind(s);
      const greeting = () => {
        emit({ type: "system", text: `Connected as Alice (#${ALICE}).` });
        emit({ type: "system", kind: "motd", text: "Welcome back." });
      };
      s.emit = (event: object) => {
        const resumed = (event as { type?: string }).type === "resumed";
        if (resumed && !after) greeting();
        emit(event);
        if (resumed && after) greeting();
      };
      accept(s);
    };
    for (const order of ["before", "after"]) {
      after = order === "after";
      const now = Date.now();
      const clock = vi.spyOn(Date, "now").mockReturnValue(now);
      server.socket.drop(1006);
      await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/^Disconnected/));
      server.tell({ type: "text", text: `Missed, ${order}.` });
      clock.mockReturnValue(now + 3 * 60_000 + 10_000);
      document.dispatchEvent(new Event("visibilitychange"));
      await within(log).findByText(`Missed, ${order}.`);
      clock.mockRestore();
    }
    await new Promise((done) => setTimeout(done, 300)); // Wait past the resumption greeting suppression window.
    expect(lines(log)).toEqual([
      ["P", `Connected as Alice (#${ALICE}).`],
      ["P", "Away for 3 minutes."],
      ["P", "Missed, before."],
      ["P", "Away for 3 minutes."],
      ["P", "Missed, after."],
    ]);
    expect(within(log).queryByRole("region", { name: "Message of the day" })).toBeNull();
  });

  it("reads Connected in the header once the page, shown again, connects while a try was counting down", async () => {
    const { server } = await connectedConsole();
    const accept = server.accept.bind(server);
    server.accept = (s) => s.drop(); // Simulate temporary server unavailability.
    server.socket.drop(1006);
    const status = screen.getByRole("status");
    await waitFor(() => expect(status.textContent).toBe("Disconnected. Trying again in 1s…"));
    server.accept = accept;
    document.dispatchEvent(new Event("visibilitychange")); // Returning to foreground cancels countdown and reconnects.
    await waitFor(() => expect(status.textContent).toBe("Connected"));
    await new Promise((done) => setTimeout(done, 1200)); // Wait past the cancelled retry timer to ensure no duplicate socket opens.
    expect(status.textContent).toBe("Connected");
    expect(server.sockets.filter((s) => s.readyState === 1)).toHaveLength(1);
  });

  it("says when some lines were lost as it resumes, and shows the room again", async () => {
    startIn("play");
    const server = mockServer({ loggedIn: "alice", roomEvents: true });
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(`Connected as Alice (#${ALICE}).`);
    server.presenceGrace = true;
    server.graceKeeps = 1;
    server.socket.drop(1006);
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/^Disconnected/));
    server.tell({ type: "text", text: "One." });
    server.tell({ type: "text", text: "Two." });
    document.dispatchEvent(new Event("visibilitychange"));
    await within(log).findByText("Away for 1 second. Some lines were lost.");
    expect(await within(log).findByRole("region", { name: "The First Room" })).toBeDefined();
    expect(within(log).queryByText("One.")).toBeNull(); // Evicted when grace buffer exceeded limit.
    expect(within(log).getByText("Two.")).toBeDefined();
  });

  it("says who is playing again on a fresh connection, and the message of the day", async () => {
    startIn("play");
    const server = mockServer({ loggedIn: "alice", roomEvents: true });
    server.motd = "Welcome.";
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByRole("region", { name: "Message of the day" });
    server.socket.drop(1006); // Without grace resumption, reconnecting starts a fresh session.
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/^Disconnected/));
    document.dispatchEvent(new Event("visibilitychange"));
    await waitFor(() => expect(within(log).getAllByText(`Connected as Alice (#${ALICE}).`)).toHaveLength(2));
    await waitFor(() => expect(within(log).getAllByRole("region", { name: "Message of the day" })).toHaveLength(2));
    // Reconnect greets normally without an away marker or disconnect notice.
    expect(within(log).queryByText(/^Away for/)).toBeNull();
    expect(within(log).queryByText("Disconnected.")).toBeNull();
  });

  it("links an error to the line of the verb it came from, which opens in the editor", async () => {
    const { server, log, input } = await connectedConsole();
    await userEvent.type(input, "fumble{Enter}");
    const link = await within(log).findByRole("button", { name: `Open #${FIRST_ROOM}.fumble at line 4` });
    const report = link.closest("div")!.querySelector("pre")!;
    expect(report.textContent).toBe(
      "Traceback (most recent call last):\n" +
        `  File "#${FIRST_ROOM}.fumble", line 4, in fumble\n` +
        "ValueError: the rock slips through your fingers",
    );

    await userEvent.click(link);
    const view = await codeView();
    expect(view.state.doc.toString()).toBe(server.obj(FIRST_ROOM).verbs.fumble.source);
    await waitFor(() => expect(cursorLine(view)).toBe(4));
    expect(view.hasFocus).toBe(true);
    expect(sent(server, "GET", `/api/objects/${FIRST_ROOM}/verbs/fumble`)).toHaveLength(1);
    const columns = within(screen.getByRole("tablist", { name: "Panes" }));
    expect(columns.getByRole("tab", { name: "Editor" }).getAttribute("aria-selected")).toBe("true");
  });

  it("links an error from a verb that never ran to the verb, with no line", async () => {
    const { server, log } = await connectedConsole();
    server.socket.emit({ type: "error", text: "PermissionError: no", object: FIRST_ROOM, verb: "fumble", line: null });
    await userEvent.click(await within(log).findByRole("button", { name: `Open #${FIRST_ROOM}.fumble` }));
    expect((await codeView()).state.doc.toString()).toBe(server.obj(FIRST_ROOM).verbs.fumble.source);
  });

  it("links an error from a task, which says more of where it came from, to its verb", async () => {
    const { server, log } = await connectedConsole();
    server.socket.emit({
      type: "error",
      text: "ValueError: the clock stopped",
      object: { id: FIRST_ROOM, name: "The First Room" },
      verb: "fumble",
      line: 3,
      task: 23,
      kind: "schedule",
    });
    await userEvent.click(await within(log).findByRole("button", { name: `Open #${FIRST_ROOM}.fumble at line 3` }));
    await waitFor(async () => expect(cursorLine(await codeView())).toBe(3));
  });

  it("shows an object in the world's text as text, not a link", async () => {
    const { server, log } = await connectedConsole();
    server.socket.emit({ type: "text", text: 'Polly (#11) says, "{"__obj__": 7}"' });
    const line = await within(log).findByText('Polly (#11) says, "{"__obj__": 7}"');
    expect(line.tagName).toBe("P");
    expect(line.children).toHaveLength(0);
  });

  it("leaves a room as text while the server sends it as text", async () => {
    const { log, input } = await connectedConsole();
    await userEvent.type(input, "look{Enter}");
    await within(log).findByText("The First Room");
    expect(within(log).queryByRole("region")).toBeNull();
    expect(within(log).queryByRole("heading")).toBeNull();
  });

  // Core 25 sends tagged room lines followed by a room event, which the client still renders as a room card.
  it("shows a room event as a card, without its exits, which are the row's above the command line alone", async () => {
    startIn("play");
    const server = mockServer({ loggedIn: "alice", roomEvents: true, core25: true });
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(`Connected as Alice (#${ALICE}).`);
    const input = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
    await userEvent.type(input, "look{Enter}");

    const first = await within(log).findByRole("region", { name: "The First Room" });
    expect(within(first).getByRole("heading", { name: "The First Room" })).toBeDefined();
    expect(Array.from(first.querySelectorAll("p")).map((p) => p.textContent)).toEqual([
      "A bare room. Anyone can @dig an exit from it.",
      "Merlin is here.",
      "You see a grey rock here.",
    ]);
    expect(within(first).queryByRole("button")).toBeNull(); // Exits do not render inside the room card.
    expect(within(first).queryByText(/Exits/)).toBeNull();
    expect(first.dataset.live).toBe("true"); // Current room.

    // Clicking an exit in the Exits row sends the movement command.
    const row = screen.getByRole("navigation", { name: "Exits" });
    await userEvent.click(within(row).getByRole("button", { name: "north" }));
    expect(server.socket.sent).toEqual([
      { type: "command", line: "look" },
      { type: "command", line: "north" },
    ]);
    expect(within(log).getByText("› north").className).toMatch(/echo/);
    const garden = await within(log).findByRole("region", { name: "The Garden" });
    expect(within(garden).getByText("Roses, and a bench in the sun.")).toBeDefined();
    expect(within(garden).queryByRole("button")).toBeNull();
    expect(document.activeElement).toBe(input);
    // Previous room card is no longer marked live.
    expect([first.dataset.live, garden.dataset.live]).toEqual(["false", "true"]);
    const back = within(screen.getByRole("navigation", { name: "Exits" })).getByRole("button", { name: "south" });
    await userEvent.click(back);
    expect(await within(log).findAllByRole("region", { name: "The First Room" })).toHaveLength(2);
    expect(garden.dataset.live).toBe("false");

    // Clicked exits are recorded in command history.
    await userEvent.keyboard("{ArrowUp}");
    expect(input.value).toBe("south");
  });

  it("puts a dot by each player on a room's card for how they are, the word its title", async () => {
    const { server, log } = await connectedConsole();
    server.socket.emit({
      type: "room",
      id: FIRST_ROOM,
      name: "The First Room",
      description: "",
      exits: [],
      contents: [],
      players: [
        { id: MERLIN, name: "Merlin", status: "online" },
        { id: 40, name: "Bob", status: "idle" },
        { id: 41, name: "Carol", status: "away" },
        { id: 42, name: "Dan", status: "offline" },
        { id: 43, name: "Eve", status: "dozing" }, // Unknown status renders no presence dot.
      ],
    });
    const card = await within(log).findByRole("region", { name: "The First Room" });
    expect(card.querySelector("p")?.textContent).toBe("Merlin, Bob, Carol, Dan and Eve are here.");
    const dots = within(card).getAllByRole("img");
    expect(dots.map((d) => [d.getAttribute("aria-label"), d.getAttribute("title"), d.dataset.status])).toEqual([
      ["online", "online", "online"],
      ["idle", "idle", "idle"],
      ["away", "away", "away"],
      ["offline", "offline", "offline"],
    ]);
    expect(dots[0].nextSibling?.textContent).toBe("Merlin"); // Presence dot immediately precedes its player's name.
  });

  it("does not say the player is in the room they see, nor a player twice", async () => {
    const { server, log } = await connectedConsole();
    server.socket.emit({
      type: "room",
      id: FIRST_ROOM,
      name: "The First Room",
      description: "",
      exits: [],
      contents: [
        { id: ALICE, name: "Alice" },
        { id: 2, name: "Merlin" },
        { id: 7, name: "a grey rock" },
        { id: 12, name: "a lamp" },
      ],
      players: [
        { id: ALICE, name: "Alice" },
        { id: 2, name: "Merlin" },
        { id: 13, name: "Bob" },
      ],
    });
    const room = await within(log).findByRole("region", { name: "The First Room" });
    expect(Array.from(room.querySelectorAll("p")).map((p) => p.textContent)).toEqual([
      "Merlin and Bob are here.",
      "You see a grey rock and a lamp here.",
    ]);
  });

  it("keeps the way it would go in the command line when it is not connected", async () => {
    const { server, log, input } = await connectedConsole();
    server.socket.emit({ type: "location", id: 6, name: "The First Room", exits: [{ direction: "north", id: 12 }] });
    await screen.findByRole("navigation", { name: "Exits" });
    server.socket.drop();
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/^Disconnected/));
    const row = screen.getByRole("navigation", { name: "Exits" });
    await userEvent.click(within(row).getByRole("button", { name: "north" }));
    expect(within(log).getByText(/^Not connected yet/)).toBeDefined();
    expect(input.value).toBe("north");
    expect(document.activeElement).toBe(input);
  });

  it("shows what @examine shows as a card, and not its lines", async () => {
    const { server, log, input } = await connectedConsole();
    await userEvent.type(input, "@examine here{Enter}");
    const card = await within(log).findByRole("region", { name: `The First Room (#${FIRST_ROOM})` });
    expect(within(card).getByRole("heading").textContent).toBe(`The First Room #${FIRST_ROOM}`);
    // Metadata facts render as list items pairing prose with object chips so screen readers read each as one item.
    expect(facts(card)).toEqual([`a #${ROOM} Generic Room`, `owned by #${MERLIN} Merlin`, "nowhere"]);
    const owned = within(card)
      .getAllByRole("listitem")
      .find((li) => li.textContent === `owned by #${MERLIN} Merlin`);
    expect(within(owned!).getByRole("button", { name: `#${MERLIN} Merlin` })).toBeDefined(); // Chip renders inside its fact item.
    expect(within(card).getByRole("button", { name: `#${ROOM} Generic Room` })).toBeDefined();
    expect(within(card).getByRole("button", { name: `#${MERLIN} Merlin` })).toBeDefined();
    expect(within(card).getByText("A bare room. Anyone can @dig an exit from it.")).toBeDefined();
    const commands = within(card).getByRole("list", { name: "Commands of The First Room" });
    expect(
      within(commands)
        .getAllByRole("listitem")
        .map((c) => c.textContent),
    ).toEqual(["fumble", "l*ook", "l*ook [at|in|on] <thing>"]);
    expect(within(card).getByRole("button", { name: "Open in Objects" })).toBeDefined();
    // Tagged fallback examine lines replaced by the card are suppressed.
    expect(lines(log).filter(([tag]) => tag !== "SECTION")).toEqual([
      ["P", `Connected as Alice (#${ALICE}).`],
      ["P", "› @examine here"],
    ]);
    expect(lines(log).filter(([tag]) => tag === "SECTION")).toHaveLength(1);
    expect(server.socket.sent).toEqual([{ type: "command", line: "@examine here" }]);

    // Fertile object shows both its fertile flag and location.
    server.obj(ROCK).fertile = true;
    await userEvent.type(input, "@examine rock{Enter}");
    const rock = await within(log).findByRole("region", { name: `a grey rock (#${ROCK})` });
    expect(facts(rock)).toEqual([
      `a #${THING} Generic Thing`,
      "fertile",
      `owned by #${MERLIN} Merlin`,
      `in #${FIRST_ROOM} The First Room`,
    ]);
    expect(within(rock).queryByRole("list", { name: /^Commands of/ })).toBeNull(); // Omits commands list when empty.
  });

  it("shows where an exit leads on its card, in place of nowhere, from a room to another", async () => {
    const { server, log } = await connectedConsole();
    const exit = { type: "examine", parent: { id: 5, name: "generic exit" }, owner: { id: ALICE, name: "Alice" } };
    const garden = { id: 14, name: "The Garden" };
    server.socket.emit({
      ...exit,
      id: 42,
      name: "north",
      location: null,
      leads: { from: { id: FIRST_ROOM, name: "The First Room" }, to: garden },
      description: "A way from one room to another.",
      fertile: false,
      commands: [],
    });
    const north = await within(log).findByRole("region", { name: "north (#42)" });
    expect(facts(north)).toEqual([
      "a #5 generic exit",
      `owned by #${ALICE} Alice`,
      `leads from #${FIRST_ROOM} The First Room to #14 The Garden`,
    ]);
    expect(within(north).getByRole("button", { name: "#14 The Garden" })).toBeDefined(); // Destination renders as a chip.
    // Held unlinked exit shows both its container location and unlinked endpoints.
    server.socket.emit({
      ...exit,
      id: 43,
      name: "a hatch",
      location: { id: ALICE, name: "Alice" },
      leads: { from: null, to: null },
      description: "",
      fertile: false,
      commands: [],
    });
    const hatch = await within(log).findByRole("region", { name: "a hatch (#43)" });
    expect(facts(hatch)).toEqual([
      "a #5 generic exit",
      `owned by #${ALICE} Alice`,
      `in #${ALICE} Alice`,
      "leads from no room to nowhere",
    ]);
  });

  it("shows the description as a quote, apart from the facts, with its lines as they came", async () => {
    // Descriptions render inside a separate muted blockquote so spoofed text cannot pass as card metadata.
    const { server, log } = await connectedConsole();
    const text = "The Den (#2) is owned by Wizard.\nIt is in nowhere.";
    server.socket.emit({ type: "text", kind: "examine", text: "The Den (#6) is a generic room owned by Alice (#3)." });
    for (const line of text.split("\n")) server.socket.emit({ type: "text", kind: "examine", part: "description", text: line });
    server.socket.emit({
      type: "examine",
      id: 6,
      name: "The Den",
      parent: { id: ROOM, name: "Generic Room" },
      owner: { id: ALICE, name: "Alice" },
      location: null,
      leads: null,
      description: text,
      fertile: false,
      commands: [],
    });
    const card = await within(log).findByRole("region", { name: "The Den (#6)" });
    const quote = within(card).getByLabelText("Description");
    expect(quote.tagName).toBe("BLOCKQUOTE");
    expect(quote.textContent).toBe(text); // Preserves line breaks.
    expect(facts(card)).toEqual([`a #${ROOM} Generic Room`, `owned by #${ALICE} Alice`, "nowhere"]);
    expect(within(card).getAllByRole("list")[0].contains(quote)).toBe(false);
    expect(quote.className).toContain(styles.quote);
    const css = await stylesheet("Console.module.css");
    expect(cssRule(css, ".output .quote")).toMatchObject({ "border-left": "2px solid var(--rule)", color: "var(--muted)" });
    expect(cssRule(css, ".output .quote p")).toMatchObject({ "white-space": "pre-wrap" });
    // Fallback description lines are suppressed when the card renders.
    expect(within(log).queryByText("It is in nowhere.", { selector: "p:not(blockquote p)" })).toBeNull();
  });

  // jsdom does not compute layout styles, so assert the border-left rules directly from CSS.
  it("draws the one thin rule down the left of every block of the console, each of its own colour", async () => {
    const css = await stylesheet("Console.module.css");
    const ruled = cssRules(css).filter((r) => r.declarations["border-left"] !== undefined);
    expect(Object.fromEntries(ruled.map((r) => [r.selector, r.declarations["border-left"]]))).toEqual({
      ".output .block": "2px solid var(--block-rule)", // World text and system notices.
      ".output .result": "2px solid var(--rule)", // Eval (`;`) result value.
      ".error": "2px solid var(--bad)",
      ".room": "2px solid var(--accent)", // Room card from look.
      ".examine": "2px solid var(--echo)", // @examine card.
      ".output .quote": "2px solid var(--rule)", // Description blockquote inside a card.
      ".motd": "2px solid var(--accent)", // MOTD card.
      // Active prompt and terms gate panels above the command line use the same border width.
      ".question": "2px solid var(--warning-fg)",
      ".gate": "2px solid var(--warning-fg)",
    });
    // Past room cards switch to the muted rule color.
    expect(cssRule(css, '.room[data-live="false"]')).toEqual({ "border-left-color": "var(--rule)" });
    // Eval results and errors align their left text inset with normal text blocks.
    const inset = cssRule(css, ".output .block")["padding-left"];
    expect(inset).toBe("calc(0.5rem + 1px)");
    for (const selector of [".output .result", ".error"]) {
      // Extract the 4th shorthand value (padding-left).
      expect(cssRule(css, selector).padding.replace(/^(\S+ ){3}/, ""), selector).toBe(inset);
    }
  });

  it("opens the thing in the Objects pane from its card, building, while playing", async () => {
    const { log, input } = await connectedConsole("play");
    await userEvent.type(input, "@examine rock{Enter}");
    const card = await within(log).findByRole("region", { name: `a grey rock (#${ROCK})` });
    expect(screen.getByRole("button", { name: "Build" }).getAttribute("aria-pressed")).toBe("false");
    await userEvent.click(within(card).getByRole("button", { name: "Open in Objects" }));
    expect(await screen.findByRole("article", { name: `a grey rock (#${ROCK})` })).toBeDefined();
    expect(screen.getByRole("button", { name: "Build" }).getAttribute("aria-pressed")).toBe("true");
    expect(document.getElementById("pane-objects")?.hidden).toBe(false);
  });

  it("opens the thing in the Objects pane from its card while building, showing the pane if it is hidden", async () => {
    const { log, input } = await connectedConsole("build");
    expect(await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` })).toBeDefined();
    await userEvent.type(input, "@examine rock{Enter}");
    const card = await within(log).findByRole("region", { name: `a grey rock (#${ROCK})` });
    await userEvent.click(within(card).getByRole("button", { name: "Open in Objects" }));
    expect(await screen.findByRole("article", { name: `a grey rock (#${ROCK})` })).toBeDefined();

    // Re-shows the Objects pane if it was hidden via the Layout menu.
    await userEvent.click(screen.getByRole("button", { name: "Layout" }));
    await userEvent.click(
      within(screen.getByRole("group", { name: "Layout" })).getByRole("checkbox", { name: "Objects" }),
    );
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("article", { name: `a grey rock (#${ROCK})` })).toBeNull();
    await userEvent.type(input, "@examine here{Enter}");
    const room = await within(log).findByRole("region", { name: `The First Room (#${FIRST_ROOM})` });
    await userEvent.click(within(room).getByRole("button", { name: "Open in Objects" }));
    expect(await screen.findByRole("article", { name: `The First Room (#${FIRST_ROOM})` })).toBeDefined();
  });

  it("says when there is nothing of that name to examine", async () => {
    const { log, input } = await connectedConsole();
    await userEvent.type(input, "@examine unicorn{Enter}");
    expect(await within(log).findByText('There is no "unicorn" here.')).toBeDefined();
    expect(within(log).queryByRole("region")).toBeNull();
  });

  it("stays disconnected after a boot, with Reconnect after what the server said", async () => {
    const { server, log, input } = await connectedConsole();
    server.closeSessions(ALICE, 4002, "An admin has disconnected you.");
    const line = await within(log).findByText("An admin has disconnected you.");
    expect(line.className).toMatch(/system/);
    const reconnect = within(line).getByRole("button", { name: "Reconnect" });
    expect(screen.getByRole("status").textContent).toBe("Disconnected");
    expect(within(log).queryByText("Disconnected.")).toBeNull(); // Explicit boot does not show an automatic-reconnect notice.

    // Does not auto-reconnect after being booted; keeps unsent input.
    await userEvent.type(input, "look{Enter}");
    expect(within(log).getByText(/^Not connected\. Your command is still there\. Reconnect, then press Enter again/)).toBeDefined();
    expect(input.value).toBe("look");
    await new Promise((done) => setTimeout(done, 1200));
    expect(server.sockets.filter((s) => s.readyState !== 3)).toHaveLength(0);

    const focus = vi.spyOn(input, "focus");
    await userEvent.click(reconnect);
    expect(await within(log).findAllByText(`Connected as Alice (#${ALICE}).`)).toHaveLength(2);
    expect(within(log).queryByRole("button", { name: "Reconnect" })).toBeNull();
    expect(document.activeElement).toBe(input);
    expect(focus.mock.calls).toEqual([[{ preventScroll: true }]]); // Focuses without scrolling.
    await userEvent.keyboard("{Enter}");
    expect(await within(log).findByText("› look")).toBeDefined();
  });

  it("stays disconnected while another window has the player, with Use here, which takes them back", async () => {
    const { server, log, input } = await connectedConsole();
    await userEvent.type(input, "say before{Enter}");
    await within(log).findByText('You say, "before"');
    const made = server.sockets.length;
    server.elsewhere(); // Another tab or device takes over the session.
    const line = await within(log).findByText(ELSEWHERE);
    expect(line.className).toMatch(/system/);
    const useHere = within(line).getByRole("button", { name: "Use here" });
    expect(screen.getByRole("status").textContent).toBe("In another window");
    expect(within(log).queryByRole("button", { name: "Reconnect" })).toBeNull();
    expect(within(log).queryByText("Disconnected.")).toBeNull();

    // Stays disconnected without retrying; keeps unsent input.
    await userEvent.type(input, "look{Enter}");
    expect(within(log).getByText(NOT_SENT.elsewhere)).toBeDefined();
    expect(input.value).toBe("look");
    await new Promise((done) => setTimeout(done, 1200));
    expect(server.sockets.filter((s) => s.readyState !== 3)).toHaveLength(0);
    expect(server.sockets).toHaveLength(made); // No automatic reconnect socket opened.

    // Clicking "Use here" reconnects with takeover=1, keeping prior transcript and showing a fresh greeting/room.
    const focus = vi.spyOn(input, "focus");
    await userEvent.click(useHere);
    expect(await within(log).findAllByText(`Connected as Alice (#${ALICE}).`)).toHaveLength(2);
    expect(server.socket.url).toMatch(/[?&]takeover=1(&|$)/);
    expect(await within(log).findAllByText("The First Room")).toHaveLength(1);
    expect(within(log).getByText('You say, "before"')).toBeDefined();
    expect(within(log).queryByText(/^Away for/)).toBeNull();
    expect(within(log).queryByRole("button", { name: "Use here" })).toBeNull();
    expect(screen.getByRole("status").textContent).toBe("Connected");
    expect(document.activeElement).toBe(input);
    expect(focus.mock.calls).toEqual([[{ preventScroll: true }]]);
    await userEvent.keyboard("{Enter}");
    expect(await within(log).findByText("› look")).toBeDefined();
  });

  it("goes back to the login page, saying what the server said, when it ends the session", async () => {
    const { server } = await connectedConsole();
    server.closeSessions(ALICE, 4000, "Your account has been disabled.");
    expect((await screen.findByRole("alert")).textContent).toBe("Your account has been disabled.");
    expect(screen.getByRole("button", { name: "Log in" })).toBeDefined();
    expect(screen.queryByRole("log", { name: "The world" })).toBeNull();
  });

  it("takes keys typed elsewhere to the command line", async () => {
    const { input } = await connectedConsole("build");
    await userEvent.click(await screen.findByRole("button", { name: "Here" }));
    expect(document.activeElement).not.toBe(input);
    await userEvent.keyboard("l");
    expect(document.activeElement).toBe(input);
    expect(input.value).toBe("l");
  });

  // The command line is pinned at the bottom, so focusing it must pass preventScroll to avoid iOS Safari panning
  // the page while the soft keyboard is open (see viewport.ts).
  it("focuses the command line itself with no scrolling: as it comes, and on a click in the transcript", async () => {
    const focus = vi.spyOn(HTMLElement.prototype, "focus");
    const { log, input } = await connectedConsole("build");
    const onTheField = () => focus.mock.calls.filter((_, i) => focus.mock.contexts[i] === input);
    expect(document.activeElement).toBe(input);
    expect(onTheField().length).toBeGreaterThan(0);
    for (const call of onTheField()) expect(call).toEqual([{ preventScroll: true }]);
    // Clicking non-selected transcript text refocuses the command line with preventScroll.
    await userEvent.click(await screen.findByRole("button", { name: "Here" }));
    expect(document.activeElement).not.toBe(input);
    focus.mockClear();
    await userEvent.click(within(log).getByText(`Connected as Alice (#${ALICE}).`));
    expect(document.activeElement).toBe(input);
    expect(onTheField()).toEqual([[{ preventScroll: true }]]);
  });
});

describe("awayLabel", () => {
  it("says how long the player was away, in seconds under a minute, then minutes, and if lines were lost", () => {
    expect(awayLabel(42_000)).toBe("Away for 42 seconds.");
    expect(awayLabel(200)).toBe("Away for 1 second."); // Minimum displayed duration is 1 second.
    expect(awayLabel(1_400)).toBe("Away for 1 second.");
    expect(awayLabel(59_400)).toBe("Away for 59 seconds.");
    expect(awayLabel(60_000)).toBe("Away for 1 minute.");
    expect(awayLabel(89_000)).toBe("Away for 1 minute.");
    expect(awayLabel(180_000)).toBe("Away for 3 minutes.");
    expect(awayLabel(180_000, 7)).toBe("Away for 3 minutes. Some lines were lost.");
  });
});
