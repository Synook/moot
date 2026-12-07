// Tests for in-console messaging: inbox/thread cards, message menus, compose box, overlong-line migration, header
// badge, and player name menus (`Letters.tsx`, `Console.tsx`, `Workspace.tsx`).

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { messageParts } from "../../commands";
import {
  ALICE,
  FIRST_ROOM,
  INBOX_EMPTY as INBOX_EMPTY_LINE,
  MERLIN,
  NO_NEW_MESSAGES as NO_NEW_MESSAGES_LINE,
  noMessagesWith,
  ROCK,
  tooManyMessages,
  type MockServer,
} from "../../mock/server";
import { agoLabel, MAX_MESSAGE, whenLabel, type NamePart, type ThingInReach } from "../../moot";
import { atWidth, make, mockServer, sent, startIn } from "../../test/helpers";
import { MESSAGE_HOLDS, MOVE_TO_MESSAGE } from "./CommandLine";
import { GAG, MENU_ANSWER_FIRST, SEND_MESSAGE } from "./Console";
import { EARLIER, ENTER_SENDS, foldsAt, INBOX_HEADING, NEW_MESSAGES, SHOW_LESS, SHOW_REST } from "./Letters";
import { MENU_MORE } from "../objects/Parts";
import { messagesLabel, SAID_FOR, type Mode } from "../workspace/Workspace";
import partStyles from "../objects/Parts.module.css";

const HOUR = 3_600_000;

/** Renders the app logged in as Alice with room events, message commands, and Merlin online, applying optional setup via `before`. */
async function connected(
  options: { mode?: Mode; pointer?: "fine" | "coarse"; width?: number; before?: (server: MockServer) => void } = {},
) {
  startIn(options.mode ?? "play");
  if (options.pointer || options.width) atWidth(options.width ?? 1440, options.pointer ?? "fine");
  const server = mockServer({ loggedIn: "alice", roomEvents: true });
  server.statuses.set(MERLIN, "online");
  server.addMessageCommands();
  options.before?.(server);
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  const input = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
  return { server, log, input };
}

/** Type `line` at the command line and send it. */
async function typeLine(input: HTMLInputElement, line: string) {
  await userEvent.click(input);
  await userEvent.type(input, `${line}{Enter}`);
}

/** Returns command lines sent over the WebSocket starting at index `from`. */
const linesSent = (server: MockServer, from = 0) =>
  server.socket.sent
    .slice(from)
    .flatMap((m) => ((m as { type?: string }).type === "command" ? [(m as { line: string }).line] : []));

/** Creates a new offline player account named `name` in The First Room and returns its object ID. */
const another = (server: MockServer, name: string) => server.makePlayer(name.toLowerCase(), name, null).player;

describe("@inbox's card", () => {
  it("is a heading, then a row a conversation, the newest first, its name a name's, and a row reads it", async () => {
    const now = Date.now();
    const { server, log, input } = await connected({
      before: (server) => {
        const bob = another(server, "Bob");
        server.sendMessage(bob, ALICE, "Are you there?", now - 30 * HOUR);
        server.sendMessage(ALICE, bob, "I am now.\nWhat is it?", now - 29 * HOUR);
        for (const m of server.messages) m.read = true; // Mark Bob's thread as already read.
        server.sendMessage(MERLIN, ALICE, "Meet me at the docks.", now - 3 * HOUR);
        server.sendMessage(MERLIN, ALICE, "Bring a lamp.", now - 2 * HOUR);
      },
    });
    await typeLine(input, "@inbox");
    const card = await within(log).findByRole("region", { name: INBOX_HEADING });
    expect(within(card).getByRole("heading", { name: INBOX_HEADING })).toBeDefined();
    const rows = within(within(card).getByRole("list", { name: "Conversations" })).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    const [merlin, bob] = rows;
    // Newest conversation first: Merlin (2 unread), then Bob (read, last sent by Alice).
    expect(within(merlin).getByRole("button", { name: "Merlin" }).dataset.part).toBe("player");
    expect(within(merlin).getByText(/^2 new/)).toBeDefined();
    expect(within(merlin).getByText(agoLabel((now - 2 * HOUR) / 1000)).title).toBe(whenLabel((now - 2 * HOUR) / 1000));
    expect(merlin.querySelector("p")?.textContent).toBe("Bring a lamp.");
    expect(merlin.dataset.new).toBeDefined();
    expect(bob.querySelector("p")?.textContent).toBe("You: I am now. What is it?"); // Newlines collapse onto one preview line.
    expect(within(bob).queryByText(/new/)).toBeNull();
    expect(bob.dataset.new).toBeUndefined();

    // Row button includes unread count and timestamp in its accessible name, linked to the preview via aria-describedby.
    const read = within(merlin).getByRole("button", { name: /^Read your messages with Merlin/ });
    expect(read.textContent).toMatch(/^Read your messages with Merlin, 2 new, 2 hours ago$/);
    expect(document.getElementById(read.getAttribute("aria-describedby")!)?.textContent).toBe("Bring a lamp.");
    const before = server.socket.sent.length;
    await userEvent.click(read);
    expect(linesSent(server, before)).toEqual([`@read #${MERLIN}`]); // Sends command by object ID.
    await within(log).findByText("› @read Merlin"); // Echoes by player name.
    expect(await within(log).findByRole("region", { name: "Messages with Merlin" })).toBeDefined();

    // Clicking a sender's name opens the standard object name menu.
    await userEvent.click(within(bob).getByRole("button", { name: "Bob" }));
    expect(screen.getByRole("menu", { name: /^Bob player #\d+$/ })).toBeDefined();
  });

  it("names a gone player as the world names them, a thing's mark, and reads them by number", async () => {
    const { server, log } = await connected();
    // Includes a recycled player (#23) and a former player ("toad"), both sent with kind "thing".
    const gone: NamePart = { id: 23, name: "#23", kind: "thing" };
    const toad: NamePart = { id: 24, name: "Ann (former player)", kind: "thing" };
    const latest = { from: "them", sent_at: Date.now() / 1000 - 60, text: "Goodbye." };
    const merlin = { id: MERLIN, name: "Merlin", kind: "player", status: "online" };
    act(() =>
      server.socket.emit({
        type: "text",
        kind: "inbox",
        run: 77,
        text: "Your conversations:\n#23\nAnn (former player)\nMerlin",
        parts: ["Your conversations:\n#23\n", toad, "\n", merlin],
        card: {
          conversations: [
            { with: gone, unread: 0, latest },
            { with: toad, unread: 0, latest },
            { with: merlin, unread: 1, latest },
          ],
        },
      }),
    );
    const card = await within(log).findByRole("region", { name: INBOX_HEADING });
    const name = within(card).getByRole("button", { name: "#23" });
    expect(name.dataset.part).toBe("thing");
    expect(name.className.split(" ")).toContain(partStyles.mark);
    expect(within(card).getByRole("button", { name: "Ann (former player)" }).dataset.part).toBe("thing");
    expect(within(card).getByRole("button", { name: "Merlin" }).dataset.part).toBe("player");
    let before = server.socket.sent.length;
    await userEvent.click(within(card).getByRole("button", { name: /^Read your messages with #23/ }));
    expect(linesSent(server, before)).toEqual(["@read #23"]);
    await within(log).findByText("› @read #23");
    before = server.socket.sent.length;
    await userEvent.click(within(card).getByRole("button", { name: /^Read your messages with Ann/ }));
    expect(linesSent(server, before)).toEqual(["@read #24"]);
    // Malformed card payloads fall back to rendering plain text.
    act(() => server.socket.emit({ type: "text", kind: "inbox", text: "Your inbox, as lines.", card: { rows: 1 } }));
    expect(await within(log).findByText("Your inbox, as lines.")).toBeDefined();
  });

  it("is one tab stop, whose arrow keys go between its names and its rows", async () => {
    const { input, log } = await connected({
      before: (server) => {
        server.sendMessage(MERLIN, ALICE, "One.");
        server.sendMessage(another(server, "Bob"), ALICE, "Two.");
      },
    });
    await typeLine(input, "@inbox");
    const card = await within(log).findByRole("region", { name: INBOX_HEADING });
    const stops = [...card.querySelectorAll<HTMLElement>("[tabindex]")];
    expect(stops.map((s) => s.tabIndex)).toEqual([0, -1, -1, -1]); // Bob's name, Bob's row, Merlin's name, Merlin's row.
    stops[0].focus();
    for (const at of [1, 2, 3]) {
      await userEvent.keyboard("{ArrowDown}");
      expect(document.activeElement).toBe(stops[at]);
    }
    await userEvent.keyboard("{Home}");
    expect(document.activeElement).toBe(stops[0]);
  });
});

describe("@read's card", () => {
  it("is a line, not a card, with nothing to show: @read alone with nothing new, or a name with no messages", async () => {
    const { server, log, input } = await connected();
    await typeLine(input, "@read");
    await within(log).findByText(INBOX_EMPTY_LINE);
    server.sendMessage(ALICE, MERLIN, "Hello.");
    await typeLine(input, "@read");
    await within(log).findByText(NO_NEW_MESSAGES_LINE);
    another(server, "Bob");
    await typeLine(input, "@read bob");
    await within(log).findByText(noMessagesWith("Bob"));
    expect(within(log).queryByRole("region", { name: /^Messages with|^New messages/ })).toBeNull();
  });

  it("says who wrote each, when, whether it was new, and its words with their line breaks", async () => {
    const now = Date.now();
    const { log, input } = await connected({
      before: (server) => {
        server.sendMessage(MERLIN, ALICE, "At the docks.\nBring a lamp.\n\nAnd a rope.", now - 3 * HOUR);
        server.sendMessage(ALICE, MERLIN, "On my way.", now - 2 * HOUR);
      },
    });
    await typeLine(input, "@read merlin");
    const card = await within(log).findByRole("region", { name: "Messages with Merlin" });
    // Thread heading renders the other player as an interactive name mark.
    const heading = within(card).getByRole("heading");
    expect(heading.textContent).toBe("Messages with Merlin");
    expect(within(heading).getByRole("button", { name: "Merlin" }).dataset.part).toBe("player");
    const [theirs, mine] = within(within(card).getByRole("list", { name: "Messages with Merlin" })).getAllByRole(
      "listitem",
    );
    expect(within(mine).getByText("You")).toBeDefined();
    expect(within(mine).queryByText("new")).toBeNull(); // Outgoing messages never show a "new" badge.
    expect(within(theirs).getByRole("button", { name: "Merlin" })).toBeDefined();
    expect(within(theirs).getByText("new")).toBeDefined();
    // Timestamp shows relative time visually with full timestamp in `title` and SR-only text.
    const time = theirs.querySelector("time")!;
    const full = whenLabel((now - 3 * HOUR) / 1000);
    expect(time.textContent).toBe(`3 hours ago, ${full}, ${full}`);
    expect(time.title).toBe(full);
    expect(time.getAttribute("dateTime")).toBe(new Date(now - 3 * HOUR).toISOString());
    // Message body preserves line breaks.
    const words = theirs.querySelectorAll("p")[1];
    expect(words.textContent).toBe("At the docks.\nBring a lamp.\n\nAnd a rope.");
    expect(within(theirs).queryByRole("button", { name: SHOW_REST })).toBeNull(); // Short messages do not fold.
    expect(within(card).queryByRole("button", { name: EARLIER })).toBeNull(); // No older messages to load.
  });

  it("shows new messages from anyone for @read alone, each with whose it is", async () => {
    const { server, log, input } = await connected();
    const bob = another(server, "Bob");
    act(() => {
      server.messageFrom(MERLIN, "From Merlin.");
      server.messageFrom(bob, "From Bob.");
    });
    await typeLine(input, "@read");
    const card = await within(log).findByRole("region", { name: NEW_MESSAGES });
    expect(within(card).getByRole("heading").textContent).toBe(NEW_MESSAGES);
    const items = within(within(card).getByRole("list", { name: NEW_MESSAGES })).getAllByRole("listitem");
    expect(
      items.map((i) => [within(i).getAllByRole("button")[0].textContent, i.querySelectorAll("p")[1].textContent]),
    ).toEqual([
      ["Merlin", "From Merlin."],
      ["Bob", "From Bob."],
    ]);
    expect(within(card).queryByRole("button", { name: EARLIER })).toBeNull();
  });

  it("folds a message after about 12 lines, with Show the rest, which shows it whole and folds it again", async () => {
    const long = Array.from({ length: 20 }, (_, i) => `Line ${i + 1}.`).join("\n");
    const { log, input } = await connected({ before: (server) => server.sendMessage(MERLIN, ALICE, long) });
    await typeLine(input, "@read merlin");
    const card = await within(log).findByRole("region", { name: "Messages with Merlin" });
    const words = card.querySelectorAll("li p")[1] as HTMLElement;
    expect(words.textContent).toBe(long); // Full text stays in the DOM for copying and screen readers; CSS clamps it.
    expect(words.dataset.folded).toBeDefined();
    const fold = within(card).getByRole("button", { name: SHOW_REST });
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    expect(fold.getAttribute("aria-controls")).toBe(words.id);
    await userEvent.click(fold);
    expect(words.dataset.folded).toBeUndefined();
    expect(fold.textContent).toBe(SHOW_LESS);
    expect(fold.getAttribute("aria-expanded")).toBe("true");
    await userEvent.click(fold);
    expect(words.dataset.folded).toBeDefined();
    // Heuristic folds messages over ~12 explicit or wrapped lines.
    expect([foldsAt("a\n".repeat(11) + "a"), foldsAt("a\n".repeat(12) + "a"), foldsAt("word ".repeat(200))]).toEqual([
      false,
      true,
      true,
    ]);
  });

  it("offers Earlier messages above the first, which reads those before it", async () => {
    const { server, log, input } = await connected({
      before: (server) => {
        for (let i = 1; i <= 25; i++) server.sendMessage(MERLIN, ALICE, `Message ${i}.`, Date.now() - (30 - i) * HOUR);
        for (const m of server.messages) m.read = true;
      },
    });
    await typeLine(input, "@read merlin");
    const card = await within(log).findByRole("region", { name: "Messages with Merlin" });
    const items = card.querySelectorAll("li");
    expect(items).toHaveLength(20); // Shows the 20 most recent messages.
    const first = Number(
      within(items[0])
        .getByRole("button", { name: /^More for message \d+$/ })
        .getAttribute("aria-label")!
        .match(/\d+/)![0],
    );
    const earlier = within(card).getByRole("button", { name: EARLIER });
    expect(earlier.compareDocumentPosition(items[0]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy(); // Renders above the first message.
    const before = server.socket.sent.length;
    await userEvent.click(earlier);
    expect(linesSent(server, before)).toEqual([`@read #${MERLIN} before ${first}`]);
    await within(log).findByText(`› @read Merlin before ${first}`);
    const cards = await within(log).findAllByRole("region", { name: "Messages with Merlin" });
    await waitFor(() => expect(cards.at(-1)!.querySelectorAll("li")).toHaveLength(5));
  });
});

describe("a message's menu", () => {
  /** Opens Alice's thread with Merlin containing one incoming and one outgoing message. */
  async function letters() {
    const now = Date.now();
    const found = await connected({
      before: (server) => {
        server.sendMessage(MERLIN, ALICE, "Come to the docks.", now - 2 * HOUR);
        server.sendMessage(ALICE, MERLIN, "On my way.", now - HOUR);
      },
    });
    await typeLine(found.input, "@read merlin");
    const card = await within(found.log).findByRole("region", { name: "Messages with Merlin" });
    const [theirs, mine] = card.querySelectorAll("li");
    const number = (li: Element) =>
      Number(
        within(li as HTMLElement)
          .getByRole("button", { name: /^More for message/ })
          .getAttribute("aria-label")!
          .match(/\d+/)![0],
      );
    return { ...found, card, theirs: theirs as HTMLElement, mine: mine as HTMLElement, number };
  }

  it("replies, deletes once asked, and reports, which fills the command line for a reason", async () => {
    const { server, log, input, theirs, number } = await letters();
    const n = number(theirs);
    const open = async () => {
      await userEvent.click(within(theirs).getByRole("button", { name: `More for message ${n}` }));
      return screen.getByRole("menu", { name: `Message ${n}` });
    };
    let menu = await open();
    expect(
      within(menu)
        .getAllByRole("menuitem")
        .map((i) => i.textContent),
    ).toEqual(["Reply", "Delete", "Report"]);

    // Report populates the command line with `@report message <id> ` and places the caret at the end.
    await userEvent.click(within(menu).getByRole("menuitem", { name: "Report" }));
    expect(input.value).toBe(`@report message ${n} `);
    expect(document.activeElement).toBe(input);
    expect(input.selectionStart).toBe(input.value.length);
    await userEvent.keyboard("{Escape}");

    // Delete requires confirmation in the in-app dialog before sending.
    menu = await open();
    const before = server.socket.sent.length;
    await userEvent.click(within(menu).getByRole("menuitem", { name: "Delete" }));
    const asked = screen.getByRole("alertdialog", { name: `Delete message ${n}?` });
    expect(within(asked).getByText("It leaves your inbox. Merlin keeps theirs.")).toBeDefined();
    await userEvent.click(within(asked).getByRole("button", { name: "Cancel" }));
    expect(linesSent(server, before)).toEqual([]);
    menu = await open();
    await userEvent.click(within(menu).getByRole("menuitem", { name: "Delete" }));
    await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete" }));
    expect(linesSent(server, before)).toEqual([`@delete message ${n}`]);
    await within(log).findByText(`You delete message ${n}.`);

    // Reply opens the compose box addressed to the sender.
    menu = await open();
    await userEvent.click(within(menu).getByRole("menuitem", { name: "Reply" }));
    const box = screen.getByRole("region", { name: "Message to Merlin" });
    expect(document.activeElement).toBe(within(box).getByRole("textbox", { name: "Message to Merlin" }));
  });

  it("has no Reply or Report on the player's own message", async () => {
    const { mine, number } = await letters();
    const n = number(mine);
    await userEvent.click(within(mine).getByRole("button", { name: `More for message ${n}` }));
    const menu = screen.getByRole("menu", { name: `Message ${n}` });
    expect(
      within(menu)
        .getAllByRole("menuitem")
        .map((i) => i.textContent),
    ).toEqual(["Delete"]);
  });
});

describe("the writing box", () => {
  /** Queries the active compose box region addressed to `name` and its controls. */
  function writingBox(name: string) {
    const box = screen.getByRole("region", { name: `Message to ${name}` });
    const field = within(box).getByRole("textbox", { name: `Message to ${name}` }) as HTMLTextAreaElement;
    return {
      box,
      field,
      send: within(box).getByRole("button", { name: "Send" }),
      cancel: within(box).getByRole("button", { name: "Cancel" }),
    };
  }

  /** Opens the compose box for Merlin via the "Send a message" action in his name menu. */
  async function fromHisName(server: MockServer, log: HTMLElement) {
    act(() => server.sayBy(MERLIN, "Anyone there?"));
    const saids = await within(log).findAllByText(
      (_, el) => el?.tagName === "P" && !!el.textContent?.endsWith('Merlin says, "Anyone there?"'),
    );
    const said = saids.at(-1)!;
    await userEvent.click(within(said).getByRole("button", { name: "Merlin" }));
    const menu = screen.getByRole("menu", { name: `Merlin player #${MERLIN}` });
    await userEvent.click(within(menu).getByRole("menuitem", { name: SEND_MESSAGE }));
  }

  it("opens from Send a message in the command line's place, its field focused, the transcript above it", async () => {
    const { server, log } = await connected();
    expect(screen.getByRole("navigation", { name: "Exits" })).toBeDefined();
    await fromHisName(server, log);
    const { box, field } = writingBox("Merlin");
    expect(document.activeElement).toBe(field);
    expect(box.textContent).toMatch(/^To Merlin/);
    const to = within(box).getByText("Merlin");
    expect([to.className, to.dataset.part]).toEqual([partStyles.mark, "player"]);
    // Replaces the command line (kept hidden) and Exits row while keeping the transcript above.
    expect(screen.queryByRole("textbox", { name: "Command" })).toBeNull();
    expect(screen.getByRole("textbox", { name: "Command", hidden: true })).toBeDefined();
    expect(screen.queryByRole("navigation", { name: "Exits" })).toBeNull();
    expect(log.compareDocumentPosition(box) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(field.value).toBe("");
    // Global typing and Escape refocus the compose textarea just like the command line.
    field.blur();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(document.activeElement).toBe(field);
    field.blur();
    fireEvent.keyDown(document.body, { key: "h" });
    expect(document.activeElement).toBe(field);
  });

  it("sends with Enter under a fine pointer, Shift+Enter a line, and closes, the server's line in the transcript", async () => {
    const { server, log } = await connected({ pointer: "fine" });
    await fromHisName(server, log);
    const { box, field } = writingBox("Merlin");
    expect(within(box).getByText(ENTER_SENDS).id).toBe(field.getAttribute("aria-describedby"));
    await userEvent.type(field, "Meet me at the docks.{Shift>}{Enter}{/Shift}Bring a lamp.");
    expect(sent(server, "POST", `/api/inbox/${MERLIN}`)).toHaveLength(0);
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(screen.queryByRole("region", { name: "Message to Merlin" })).toBeNull());
    expect(sent(server, "POST", `/api/inbox/${MERLIN}`).map((r) => r.body)).toEqual([
      { text: "Meet me at the docks.\nBring a lamp." },
    ]);
    expect(
      await within(log).findByText(
        (_, el) =>
          el?.tagName === "P" && el.textContent === "You send Merlin a message: Meet me at the docks. Bring a lamp.",
      ),
    ).toBeDefined();
    // Restores and focuses the command line on fine-pointer devices.
    const input = screen.getByRole("textbox", { name: "Command" });
    expect(document.activeElement).toBe(input);
    expect(screen.getByRole("navigation", { name: "Exits" })).toBeDefined();
  });

  it("on a touch screen, focuses as it opens, starts a line on Enter, sends on Send, and opens no keyboard after", async () => {
    const { server, log } = await connected({ pointer: "coarse", width: 390 });
    expect(document.activeElement).toBe(document.body); // Touch devices do not auto-focus the command line on load.
    await fromHisName(server, log);
    const { box, field, send } = writingBox("Merlin");
    expect(document.activeElement).toBe(field); // Opening the compose box always focuses the textarea.
    expect(within(box).queryByText(ENTER_SENDS)).toBeNull(); // Enter inserts a newline on touch devices.
    expect(field.hasAttribute("aria-describedby")).toBe(false);
    await userEvent.type(field, "One.{Enter}Two.");
    expect(field.value).toBe("One.\nTwo.");
    expect(sent(server, "POST", `/api/inbox/${MERLIN}`)).toHaveLength(0);
    await userEvent.click(send);
    await waitFor(() => expect(screen.queryByRole("region", { name: "Message to Merlin" })).toBeNull());
    expect(sent(server, "POST", `/api/inbox/${MERLIN}`).map((r) => r.body)).toEqual([{ text: "One.\nTwo." }]);
    expect(document.activeElement).not.toBe(screen.getByRole("textbox", { name: "Command" })); // Avoid reopening soft keyboard.
  });

  it("opens from the compose card, for @send with no words and @reply alone, and draws no line of it", async () => {
    const { server, log, input } = await connected();
    act(() => server.messageFrom(MERLIN, "Are you coming?"));
    await typeLine(input, "@send merlin");
    expect(writingBox("Merlin").field).toBe(document.activeElement);
    expect(within(log).queryByText(/Type your message after the name/)).toBeNull();
    await userEvent.click(writingBox("Merlin").cancel);
    // Bare `@reply` opens the compose box for the most recent sender.
    await typeLine(screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement, "@reply");
    expect(writingBox("Merlin").field).toBe(document.activeElement);
  });

  it("counts the characters near the most, and Send does nothing past it", async () => {
    const { server, log } = await connected();
    await fromHisName(server, log);
    const { box, field, send } = writingBox("Merlin");
    fireEvent.change(field, { target: { value: "x".repeat(1799) } });
    expect(within(box).getByText(ENTER_SENDS)).toBeDefined();
    fireEvent.change(field, { target: { value: "x".repeat(1850) } });
    const count = within(box).getByText("1,850 of 2,000 characters.");
    expect(field.getAttribute("aria-describedby")).toBe(count.id);
    fireEvent.change(field, { target: { value: "😀".repeat(MAX_MESSAGE + 1) } }); // Counts Unicode code points to match server validation.
    expect(within(box).getByText("2,001 of 2,000 characters. Make it shorter to send it.")).toBeDefined();
    expect(send).toHaveProperty("disabled", true);
  });

  it("shows the server's lines of a send to someone not connected, and draws no line of @reply's compose", async () => {
    const { server, log, input } = await connected();
    const bob = another(server, "Bob"); // Offline recipient.
    act(() => server.messageFrom(bob, "Are you there?"));
    await typeLine(input, "@reply");
    const field = screen.getByRole("textbox", { name: "Message to Bob" });
    expect(within(log).queryByText(/Your reply goes to/)).toBeNull();
    await userEvent.type(field, "I am now.");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    const block = await within(log).findByText(
      (_, el) => el?.tagName === "P" && !!el.textContent?.startsWith("You send Bob a message: I am now."),
    );
    expect(block.textContent).toBe(
      "You send Bob a message: I am now.\nBob is not connected. Your message waits in their inbox.",
    );
  });

  it("shows a refusal in the server's words, and keeps the words", async () => {
    const { server, log } = await connected();
    server.messagesPerHour = 0;
    await fromHisName(server, log);
    const { box, field, send } = writingBox("Merlin");
    await userEvent.type(field, "Hello?");
    await userEvent.click(send);
    expect((await within(box).findByRole("alert")).textContent).toBe(tooManyMessages(0));
    expect(writingBox("Merlin").field.value).toBe("Hello?");
  });

  it("asks before Cancel or Escape lets its words go, closes at once with none, and asks before writing to another", async () => {
    const { server, log } = await connected({ pointer: "fine" });
    await fromHisName(server, log);
    const { field, cancel } = writingBox("Merlin");
    await userEvent.type(field, "Half a thought");
    await userEvent.click(cancel);
    const asked = screen.getByRole("alertdialog", { name: "Discard this message?" });
    expect(within(asked).getByText("Your message to Merlin is not sent. Its words are gone.")).toBeDefined();
    await userEvent.click(within(asked).getByRole("button", { name: "Cancel" }));
    expect(writingBox("Merlin").field.value).toBe("Half a thought");

    // Opening compose for a different player prompts before discarding an active draft.
    const bob = another(server, "Bob");
    act(() => server.sayBy(bob, "Hi."));
    const said = await within(log).findByText(
      (_, el) => el?.tagName === "P" && !!el.textContent?.endsWith('Bob says, "Hi."'),
    );
    await userEvent.click(within(said).getByRole("button", { name: "Bob" }));
    await userEvent.click(
      within(screen.getByRole("menu", { name: /^Bob player/ })).getByRole("menuitem", { name: SEND_MESSAGE }),
    );
    await userEvent.click(
      within(screen.getByRole("alertdialog", { name: "Discard this message?" })).getByRole("button", {
        name: "Cancel",
      }),
    );
    expect(writingBox("Merlin").field.value).toBe("Half a thought");

    // Escape prompts to discard; confirming closes the box and refocuses the command line.
    writingBox("Merlin").field.focus();
    await userEvent.keyboard("{Escape}");
    await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Discard" }));
    expect(screen.queryByRole("region", { name: "Message to Merlin" })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Command" }));

    // Cancel closes immediately without prompting when the draft is empty.
    await fromHisName(server, log);
    await userEvent.click(writingBox("Merlin").cancel);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.queryByRole("region", { name: "Message to Merlin" })).toBeNull();
  });

  it("keeps the command line's line and history while it is open", async () => {
    const { server, log, input } = await connected();
    await typeLine(input, "look");
    await userEvent.type(input, "say half");
    await fromHisName(server, log);
    await userEvent.click(writingBox("Merlin").cancel);
    const back = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
    expect(back.value).toBe("say half");
    await userEvent.clear(back);
    await userEvent.keyboard("{ArrowUp}");
    expect(back.value).toBe("look");
  });
});

describe("the command line's note, of a message too long for a line", () => {
  const words = "word ".repeat(220).trim(); // 1,099 characters

  it("moves an @send too long into the writing box, to that person, in one step", async () => {
    const { server, input } = await connected();
    fireEvent.change(input, { target: { value: `@send merlin ${words}` } });
    const note = await screen.findByText(
      (_, el) => el?.tagName === "P" && el.textContent!.startsWith("This line is too long."),
    );
    expect(note.textContent).toBe(
      `This line is too long. The most is 1000 characters. ${MESSAGE_HOLDS} ${MOVE_TO_MESSAGE}`,
    );
    const before = server.socket.sent.length;
    await userEvent.click(within(note).getByRole("button", { name: MOVE_TO_MESSAGE }));
    expect(linesSent(server, before)).toEqual(["@send merlin"]); // Server resolves recipient and returns a compose card.
    const field = (await screen.findByRole("textbox", { name: "Message to Merlin" })) as HTMLTextAreaElement;
    expect(field.value).toBe(words);
    expect(document.activeElement).toBe(field);
    expect((screen.getByRole("textbox", { name: "Command", hidden: true }) as HTMLInputElement).value).toBe("");
  });

  it("reads the person as the server reads a player slot, the longest name it knows, and moves @reply too", async () => {
    const { server, input } = await connected({
      before: (server) => {
        const ann = another(server, "Ann Lee");
        server.statuses.set(ann, "online");
        server.sendMessage(ann, ALICE, "Write when you can.");
      },
    });
    await waitFor(() => expect(server.log.filter((l) => l === "GET /api/commands").length).toBeGreaterThan(0));
    fireEvent.change(input, { target: { value: `@send Ann Lee ${words}` } });
    const before = server.socket.sent.length;
    await userEvent.click(await screen.findByRole("button", { name: MOVE_TO_MESSAGE }));
    expect(linesSent(server, before)).toEqual(["@send Ann Lee"]);
    expect(((await screen.findByRole("textbox", { name: "Message to Ann Lee" })) as HTMLTextAreaElement).value).toBe(
      words,
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Discard" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Command" }), { target: { value: `@reply ${words}` } });
    await userEvent.click(await screen.findByRole("button", { name: MOVE_TO_MESSAGE }));
    expect(linesSent(server, before).at(-1)).toBe("@reply");
    expect(((await screen.findByRole("textbox", { name: "Message to Ann Lee" })) as HTMLTextAreaElement).value).toBe(
      words,
    );
  });

  it("offers nothing for another line too long, and leaves a line the server refuses in the field", async () => {
    const { server, input, log } = await connected();
    fireEvent.change(input, { target: { value: `say ${words}` } });
    await screen.findByText(/^This line is too long/);
    expect(screen.queryByRole("button", { name: MOVE_TO_MESSAGE })).toBeNull();
    fireEvent.change(input, { target: { value: `@send nobody ${words}` } });
    await userEvent.click(await screen.findByRole("button", { name: MOVE_TO_MESSAGE }));
    await within(log).findByText("There is no player called nobody.");
    expect(input.value).toBe(`@send nobody ${words}`);
    expect(screen.queryByRole("region", { name: /^Message to/ })).toBeNull();
    expect(server.socket.sent.length).toBeGreaterThan(0);
  });

  it("reads a line as the writing box takes it: the command that opens it, and the words after, as typed", () => {
    const known = (name: string): ThingInReach => ({ id: 1, name, aliases: [], where: "player" });
    expect(messageParts("@send lark  hello\n there", [])).toEqual({ command: "@send lark", text: "hello\n there" });
    expect(messageParts("@send Ann Lee hi", [known("ann lee")])).toEqual({ command: "@send Ann Lee", text: "hi" });
    expect(messageParts("@send Ann Lee hi", [])).toEqual({ command: "@send Ann", text: "Lee hi" });
    expect(messageParts("@send #23 hi", [])).toEqual({ command: "@send #23", text: "hi" });
    expect(messageParts("@REPLY on my way", [])).toEqual({ command: "@reply", text: "on my way" });
    for (const none of ["@send lark", "@reply", "say hi there", "@sendlark hi"])
      expect(messageParts(none, [])).toBeNull();
  });
});

describe("the header's Messages", () => {
  const badge = () => screen.getByRole("button", { name: /^Messages(, \d+ new)?$/ });
  const said = () => document.querySelector<HTMLElement>("[data-new-messages]")!;

  it("counts the new messages, tells a screen reader of a rise, and empties that line once said", async () => {
    const { server } = await connected({ before: (server) => server.sendMessage(MERLIN, ALICE, "Waiting.") });
    await waitFor(() => expect(badge().getAttribute("aria-label")).toBe(messagesLabel(1)));
    expect(badge().textContent).toBe("Messages1");
    expect(said().textContent).toBe(""); // Initial unread count on connect is not announced via the live region.
    act(() => server.messageFrom(MERLIN, "And another."));
    await waitFor(() => expect(badge().getAttribute("aria-label")).toBe("Messages, 2 new"));
    expect(said().textContent).toBe("2 new messages.");
    await waitFor(() => expect(said().textContent).toBe(""), { timeout: SAID_FOR + 2000 }); // Live region clears after announcement.
  });

  it("runs @read while there are new messages and @inbox while not, in the console", async () => {
    const { server, log } = await connected({ before: (server) => server.sendMessage(MERLIN, ALICE, "Hello.") });
    await waitFor(() => expect(badge().getAttribute("aria-label")).toBe("Messages, 1 new"));
    let before = server.socket.sent.length;
    await userEvent.click(badge());
    expect(linesSent(server, before)).toEqual(["@read"]);
    await within(log).findByText("› @read");
    await within(log).findByRole("region", { name: NEW_MESSAGES });
    await waitFor(() => expect(badge().getAttribute("aria-label")).toBe("Messages")); // Unread count clears once read.
    before = server.socket.sent.length;
    await userEvent.click(badge());
    expect(linesSent(server, before)).toEqual(["@inbox"]);
    await within(log).findByRole("region", { name: INBOX_HEADING });
  });

  it("runs in the console from the Build view too, the console shown, and says why not while a question waits", async () => {
    const { server, log } = await connected({ mode: "build", width: 390 });
    const columns = screen.getByRole("tablist", { name: "Panes" });
    await userEvent.click(within(columns).getByRole("tab", { name: "Objects" }));
    expect(within(columns).getByRole("tab", { name: "Console" }).getAttribute("aria-selected")).toBe("false");
    let before = server.socket.sent.length;
    await userEvent.click(badge());
    expect(within(columns).getByRole("tab", { name: "Console" }).getAttribute("aria-selected")).toBe("true");
    expect(linesSent(server, before)).toEqual(["@inbox"]);
    await within(log).findByText("Your inbox is empty.");
    act(() => void server.ask("Which way?", FIRST_ROOM, () => {}));
    before = server.socket.sent.length;
    await userEvent.click(badge());
    expect(linesSent(server, before)).toEqual([]);
    expect(await within(log).findByText(MENU_ANSWER_FIRST)).toBeDefined();
  });
});

describe("a name's menu, of messages", () => {
  it("has Send a message and Gag on another player's name, Gag under More… while playing", async () => {
    const { server, log } = await connected();
    act(() => server.sayBy(MERLIN, "Hello."));
    const line = await within(log).findByText(
      (_, el) => el?.tagName === "P" && !!el.textContent?.endsWith('Merlin says, "Hello."'),
    );
    await userEvent.click(within(line).getByRole("button", { name: "Merlin" }));
    const menu = screen.getByRole("menu", { name: `Merlin player #${MERLIN}` });
    const items = () =>
      within(menu)
        .getAllByRole("menuitem")
        .map((i) => i.textContent);
    expect(items()).toEqual(["Look", SEND_MESSAGE, MENU_MORE]);
    await userEvent.click(within(menu).getByRole("menuitem", { name: MENU_MORE }));
    expect(items()).toEqual(["Look", SEND_MESSAGE, MENU_MORE, "Examine", GAG, "Open in Objects"]);
    const before = server.socket.sent.length;
    await userEvent.click(within(menu).getByRole("menuitem", { name: GAG }));
    expect(linesSent(server, before)).toEqual([`@gag #${MERLIN}`]);
    await within(log).findByText("› @gag Merlin");
  });

  it("shows Gag at once in the Build view, and none on the player's own name, nor a thing's", async () => {
    const { server, log } = await connected({ mode: "build" });
    act(() => server.sayBy(MERLIN, "Hello."));
    const line = await within(log).findByText(
      (_, el) => el?.tagName === "P" && !!el.textContent?.endsWith('Merlin says, "Hello."'),
    );
    await userEvent.click(within(line).getByRole("button", { name: "Merlin" }));
    const menu = screen.getByRole("menu", { name: `Merlin player #${MERLIN}` });
    expect(
      within(menu)
        .getAllByRole("menuitem")
        .map((i) => i.textContent),
    ).toEqual(["Look", SEND_MESSAGE, "Examine", GAG, "Open in Objects"]);
    await userEvent.keyboard("{Escape}");
    act(() =>
      server.socket.emit({
        type: "text",
        run: 90,
        text: "Alice and a grey rock.",
        parts: [
          { id: ALICE, name: "Alice", kind: "player" },
          " and ",
          { id: ROCK, name: "a grey rock", kind: "thing" },
          ".",
        ],
      }),
    );
    const own = await within(log).findByText(
      (_, el) => el?.tagName === "P" && el.textContent === "Alice and a grey rock.",
    );
    for (const name of ["Alice", "a grey rock"]) {
      await userEvent.click(within(own).getByRole("button", { name }));
      const items = within(screen.getByRole("menu"))
        .getAllByRole("menuitem")
        .map((i) => i.textContent);
      expect(items).not.toContain(GAG);
      expect(items).not.toContain(SEND_MESSAGE);
      await userEvent.keyboard("{Escape}");
    }
  });

  it("says whose a thing on a room's card is, in its first line: another's, or yours", async () => {
    const { server, log, input } = await connected({
      before: (server) => void make(server, { parent: 4, name: "a notice", where: "here" }),
    });
    await typeLine(input, "look");
    const card = await within(log).findByRole("region", { name: "The First Room" });
    await userEvent.click(within(card).getByRole("button", { name: "a grey rock" }));
    expect(screen.getByRole("menu", { name: `a grey rock thing #${ROCK}, Merlin's` })).toBeDefined();
    await userEvent.keyboard("{Escape}");
    await userEvent.click(within(card).getByRole("button", { name: "a notice" }));
    expect(screen.getByRole("menu", { name: /^a notice thing #\d+, yours$/ })).toBeDefined();
    await userEvent.keyboard("{Escape}");
    // Regular transcript lines do not include object ownership in the menu header.
    act(() =>
      server.socket.emit({
        type: "text",
        run: 91,
        text: "a grey rock",
        parts: [{ id: ROCK, name: "a grey rock", kind: "thing", owner: { id: MERLIN, name: "Merlin" } }],
      }),
    );
    const line = await within(log).findByText((_, el) => el?.tagName === "P" && el.textContent === "a grey rock");
    await userEvent.click(within(line).getByRole("button", { name: "a grey rock" }));
    expect(screen.getByRole("menu", { name: `a grey rock thing #${ROCK}` })).toBeDefined();
  });
});

describe("the Admin pane's names", () => {
  it("has a report's reporter and a message's sender as players' names, with the menu they have in a line", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "merlin", roomEvents: true });
    const bob = server.makePlayer("bob", "Bob", null).player;
    server.sendMessage(bob, ALICE, "Give me your password.");
    server.session = server.accounts.find((a) => a.player === ALICE)!;
    server.reportMessage(ALICE, bob, 1, { text: "A threat." });
    server.session = server.accounts.find((a) => a.player === MERLIN)!;
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(`Connected as Merlin (#${MERLIN}).`);
    await userEvent.click(await screen.findByRole("tab", { name: "Admin" }));
    const report = await screen.findByRole("listitem", { name: "Report 1 from Alice" });
    await userEvent.click(within(report).getByRole("button", { name: "Alice" }));
    const menu = screen.getByRole("menu", { name: `Alice player #${ALICE}` });
    expect(
      within(menu)
        .getAllByRole("menuitem")
        .map((i) => i.textContent),
    ).toEqual(["Look", SEND_MESSAGE, "Examine", GAG, "Open in Objects"]);
    // Selecting a menu action runs the command in the console.
    const before = server.socket.sent.length;
    await userEvent.click(within(menu).getByRole("menuitem", { name: "Look" }));
    expect(linesSent(server, before)).toEqual([`look #${ALICE}`]);
    await within(log).findByText("› look Alice");
    // Message sender in the reported figure also opens the player menu and can launch the compose box.
    const copy = within(report).getByRole("figure", { name: "Message from Bob" });
    await userEvent.click(within(copy).getByRole("button", { name: "Bob" }));
    await userEvent.click(
      within(screen.getByRole("menu", { name: `Bob player #${bob}` })).getByRole("menuitem", { name: SEND_MESSAGE }),
    );
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Message to Bob" }));
  });
});
