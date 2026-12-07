// Tests for the command completion popup triggered by `@` prefixes and Tab.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { commandWord, fits, isCommandWord, spells, splitWords, suggestions } from "../../commands";
import { ALICE, PET } from "../../mock/server";
import type { OfferedCommand } from "../../moot";
import { commandsAsked, make, mockServer, sent, startIn } from "../../test/helpers";

const you = { id: ALICE, name: "Alice" };
const offered = (pattern: string, scope: OfferedCommand["scope"], object = you, description = ""): OfferedCommand => ({
  pattern,
  object,
  scope,
  description,
});

describe("commands", () => {
  it("splits a pattern, or a line, into its command word and the rest, a mark being a word alone", () => {
    expect(splitWords("@lock <this> with <key>")).toEqual({
      word: "@lock",
      rest: ["<this>", "with", "<key>"],
      restText: "<this> with <key>",
    });
    expect(splitWords('"<text...>')).toEqual({ word: '"', rest: ["<text...>"], restText: "<text...>" });
    expect(splitWords("  look ")).toEqual({ word: "look", rest: [], restText: "" });
    expect(splitWords(":waves hello")).toEqual({ word: ":", rest: ["waves", "hello"], restText: "waves hello" });
  });

  it("fits a pattern to a line as far as it is typed", () => {
    expect(fits("@examine <thing...>", "@ex")).toBe(true);
    expect(fits("@examine <thing...>", "@EX")).toBe(true);
    expect(fits("@examine <thing...>", "@ey")).toBe(false);
    expect(fits("@examine <thing...>", "@examine ")).toBe(true);
    expect(fits("@examine <thing...>", "@examine the brass lamp")).toBe(true);
    expect(fits("@exa <thing...>", "@examine the lamp")).toBe(false); // Command word differs.
    expect(fits("@pronouns", "@pronouns she")).toBe(false); // Pattern accepts no arguments.
    expect(fits("@pronouns <words...>", "@pronouns she")).toBe(true);
    expect(fits("@lock <this> with <key>", "@lock here w")).toBe(true);
    expect(fits("@lock <this> with <key>", "@lock the brass box wi")).toBe(true); // Multi-word slot value.
    expect(fits("@lock <this> with <key>", "@lock here by")).toBe(true); // "by" can still be part of <this>.
    expect(fits("@lock <this>", "@lock here by")).toBe(true);
    expect(fits("@lock <this>", "@lock here")).toBe(true);
    expect(fits("look", "look at")).toBe(false);
    expect(fits("look at <thing>", "look a")).toBe(true);
    expect(fits("look at <thing>", "look on")).toBe(false);
    expect(fits('"<text...>', '"hello')).toBe(true);
    expect(fits('"<text...>', "hello")).toBe(false);
  });

  it("reads a command word cut short where its * is, as the server does", () => {
    expect(commandWord("l*ook [at|in|on] <thing>")).toEqual({ word: "look", cut: 1 });
    expect(commandWord("@exam*ine <thing...>")).toEqual({ word: "@examine", cut: 5 });
    expect(commandWord("look")).toEqual({ word: "look", cut: 4 });
    expect(commandWord("*<text...>")).toEqual({ word: "*", cut: 1 }); // Punctuation command stands alone.
    for (const word of ["l", "lo", "LOO", "look"]) expect(spells("l*ook", word)).toBe(true);
    for (const word of ["", "lk", "looks", "x"]) expect(spells("l*ook", word)).toBe(false);
    expect(spells("@exam*ine <thing...>", "@ex")).toBe(false); // Shorter than required prefix before *.
    expect(spells("look", "lo")).toBe(false); // No `*` means exact full word is required.
    // While typing the command word, any prefix matches; once arguments follow, only valid spellings match.
    expect(fits("l*ook", "lo")).toBe(true);
    expect(fits("l*ook", "lx")).toBe(false);
    expect(fits("l*ook [at|in|on] <thing>", "l rock")).toBe(true);
    expect(fits("l*ook [at|in|on] <thing>", "loo at the rock")).toBe(true);
    expect(fits("@exam*ine <thing...>", "@ex me")).toBe(false);
    expect(fits("@exam*ine <thing...>", "@exam me")).toBe(true);
  });

  it("fits words with | between them, and leaves out a word in square brackets", () => {
    expect(fits("put <thing> in|into|inside <box>", "put coin into b")).toBe(true);
    expect(fits("put <thing> in|into|inside <box>", "put coin ins")).toBe(true); // Partial prefix of "inside".
    expect(fits("put <thing> in|into|inside <box>", "put coin onto box")).toBe(true); // "coin onto" can still be <thing>.
    expect(fits("put in|into <thing>", "put int")).toBe(true);
    expect(fits("put in|into <thing>", "put onto")).toBe(false);
    expect(fits("look [at|in|on] <thing>", "look ")).toBe(true);
    expect(fits("look [at|in|on] <thing>", "look a")).toBe(true); // Prefix of "at" or of <thing>.
    expect(fits("look [at|in|on] <thing>", "look on the table")).toBe(true);
    expect(fits("look [at|in|on] <thing>", "look rock")).toBe(true); // Optional preposition omitted.
    expect(fits("look [at] <thing> [closely]", "look at rock clo")).toBe(true);
    expect(fits("look [at] <thing> closely", "look rock closely")).toBe(true);
    expect(fits("look [at]", "look at")).toBe(true);
    expect(fits("look [at]", "look on")).toBe(false);
    expect(fits("look [at]", "look at it")).toBe(false); // Extra unexpected argument.
  });

  it("fits a list to a <things> slot as any slot's words, and things named by where they are", () => {
    expect(fits("take <things>", "take all")).toBe(true);
    expect(fits("take <things>", "take all but the lamp")).toBe(true);
    expect(fits("take <things>", "take rock, lamp and b")).toBe(true);
    expect(fits("take <things>", "take note on desk")).toBe(true);
    expect(fits("give <things> to <person>", "give rock and lamp to B")).toBe(true);
    expect(fits("give <things> to <person>", "give all ")).toBe(true);
    expect(fits("put <things> in|into|inside|on|onto <this>", "put note on box on t")).toBe(true);
    // Suggestion includes the remaining slots as the Tab hint.
    const take = offered("take <things>", "player");
    expect(suggestions([take], "ta", false)).toMatchObject([{ word: "take", hint: "<things>", from: "you" }]);
  });

  it("lists a row for each pattern that fits, where it comes from, and what it does", () => {
    const lamp = { id: 20, name: "a lamp" };
    const box = { id: 21, name: "a box" };
    const rock = { id: 22, name: "a rock" };
    const commands = [
      offered("@examine <thing...>", "player", you, "Say what an object is."),
      offered("@dig <direction> to <name...>", "set", { id: 9, name: "building commands" }, "Dig a new room."),
      offered("look", "room", { id: 6, name: "The First Room" }, "Look around."),
      offered("wave", "feature", { id: 30, name: "social poses" }),
      offered("@lock <this> with <key>", "held", lamp, "Lock something of yours."),
      offered("@lock <this> with <key>", "room", box),
      offered("@lock <this> with <key>", "room", rock),
      offered("@commands <line>", "sys", { id: 0, name: "The System Object" }),
    ];
    // Command-set commands display the name of the set they come from.
    expect(suggestions(commands, "@", true).map((r) => [r.pattern, r.from, r.description])).toEqual([
      ["@examine <thing...>", "you", "Say what an object is."],
      ["@dig <direction> to <name...>", "building commands", "Dig a new room."],
      ["@lock <this> with <key>", "a lamp and 2 more", "Lock something of yours."],
      ["@commands <line>", "The System Object", ""],
    ]);
    expect(suggestions(commands, "@l", true)[0]).toMatchObject({ word: "@lock", hint: "<this> with <key>" });
    expect(suggestions(commands.slice(4, 6), "@l", true)[0].from).toBe("a lamp and a box");
    // Non-meta mode (`meta = false`) includes non-`@` commands triggered via Tab.
    expect(suggestions(commands, "w", false).map((r) => [r.pattern, r.from])).toEqual([["wave", "a feature"]]);
    expect(suggestions(commands, "lo", false).map((r) => r.pattern)).toEqual(["look"]);
    expect(suggestions(commands, "lo", true)).toEqual([]);
    // Abbreviated patterns preserve `*` in `pattern` while expanding `word` for Tab completion.
    const short = [offered("l*ook [at|in|on] <thing>", "room"), offered("@exam*ine <thing...>", "player")];
    expect(suggestions(short, "l", false)).toMatchObject([
      { pattern: "l*ook [at|in|on] <thing>", word: "look", hint: "[at|in|on] <thing>" },
    ]);
    expect(suggestions(short, "l in b", false).map((r) => r.word)).toEqual(["look"]);
    expect(suggestions(short, "@exa", true)).toMatchObject([{ pattern: "@exam*ine <thing...>", word: "@examine" }]);
    // Partial prefixes are not full command words, so Enter expands to the selected popup row.
    const rows = suggestions(short, "@exa", true);
    expect([isCommandWord(rows, "@exa"), isCommandWord(rows, "@EXAMINE")]).toEqual([false, true]);
  });
});

/** Render the app as Alice and wait for the initial connection and command list. */
async function connectedConsole() {
  startIn("play");
  const server = mockServer({ loggedIn: "alice", roomEvents: true });
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  await commandsAsked(server);
  const input = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
  return { server, log, input };
}

const popup = () => screen.queryByRole("listbox", { name: "Commands" });
/** Return the active inline pattern hint text above the command line, or null if absent. */
const hint = () => document.querySelector("[data-hint]")?.textContent ?? null;
const rows = () =>
  within(popup()!)
    .getAllByRole("option")
    .map((o) => [o.querySelector("code")?.textContent, o.children[1]?.textContent]);

describe("CommandLine, the popup of commands", () => {
  it("lists the commands that start with @ as the line does, with where each comes from and what it does", async () => {
    const { input } = await connectedConsole();
    expect(popup()).toBeNull();
    await userEvent.type(input, "@");
    await waitFor(() => expect(popup()).not.toBeNull());
    expect(rows()).toEqual([
      ["@exam*ine <thing>", "you"],
      ["@pronouns", "you"],
      ["@pronouns <words...>", "you"],
      ["@recycle <thing...>", "building commands"], // From Alice's installed command set.
      ["@commands <line>", "System Object"],
    ]);
    const examine = within(popup()!).getAllByRole("option")[0];
    expect(examine.textContent).toContain("Show what something is, whose it is and where.");
    expect(examine.getAttribute("aria-selected")).toBe("true");
    expect(input.getAttribute("aria-activedescendant")).toBe(examine.id);
    expect(input.getAttribute("aria-controls")).toBe(popup()!.id);

    await userEvent.type(input, "pr");
    expect(rows().map((r) => r[0])).toEqual(["@pronouns", "@pronouns <words...>"]);
    await userEvent.type(input, "onouns s");
    expect(rows().map((r) => r[0])).toEqual(["@pronouns <words...>"]); // Only the variant that accepts arguments.
    await userEvent.clear(input);
    await userEvent.type(input, "@zz");
    expect(popup()).toBeNull(); // No matches.
  });

  it("completes the command word with Tab, and a space, with the slots in the hint above the line", async () => {
    const { server, log, input } = await connectedConsole();
    await userEvent.type(input, "@exa");
    await waitFor(() => expect(rows().map((r) => r[0])).toEqual(["@exam*ine <thing>"]));
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("@examine "); // Full command word only; pattern slots appear in the hint.
    expect([input.selectionStart, input.selectionEnd]).toEqual(["@examine ".length, "@examine ".length]);
    expect(document.activeElement).toBe(input);
    expect(popup()).toBeNull(); // Popup closes once completed.
    expect(hint()).toBe("@examine <thing>");
    await userEvent.keyboard("rock");
    expect(input.value).toBe("@examine rock");
    expect(hint()).toBe("@examine <thing>");
    await waitFor(() => expect(rows().map((r) => r[0])).toEqual(["@exam*ine <thing>"])); // Reopens as a reminder.
    await userEvent.keyboard("{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "@examine rock" });
    await within(log).findByRole("region", { name: /^a grey rock/ });
    expect(input.value).toBe("");
    expect(popup()).toBeNull();
  });

  it("moves with Up and Down, and Enter sends the line without the hint, with the word chosen", async () => {
    const { server, input } = await connectedConsole();
    await userEvent.type(input, "@pro");
    await waitFor(() => expect(rows()).toHaveLength(2));
    await userEvent.keyboard("{ArrowDown}");
    const second = within(popup()!).getAllByRole("option")[1];
    expect(second.getAttribute("aria-selected")).toBe("true");
    expect(input.getAttribute("aria-activedescendant")).toBe(second.id);
    await userEvent.keyboard("{ArrowDown}"); // Wraps back to the first option.
    expect(within(popup()!).getAllByRole("option")[0].getAttribute("aria-selected")).toBe("true");
    await userEvent.keyboard("{ArrowUp}{Tab}");
    expect(input.value).toBe("@pronouns ");
    expect(hint()).toBe("@pronouns <words...>");
    await userEvent.keyboard("{Enter}"); // Inline hint is never included in the sent line.
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "@pronouns " });
    expect(hint()).toBeNull();

    // Partial command prefix expands to the active popup selection on Enter.
    await userEvent.type(input, "@exa{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "@examine" });
    // Complete command word is sent verbatim.
    await userEvent.type(input, "@pronouns{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "@pronouns" });
    expect(server.socket.sent).toHaveLength(3);
  });

  it("closes with Escape, keeping the line, which Escape then clears; and the history opens no popup", async () => {
    const { input } = await connectedConsole();
    await userEvent.type(input, "@ex");
    await waitFor(() => expect(popup()).not.toBeNull());
    await userEvent.keyboard("{Escape}");
    expect(popup()).toBeNull();
    expect(input.value).toBe("@ex");
    await userEvent.keyboard("a");
    expect(popup()).not.toBeNull(); // Reopens on subsequent typing.
    await userEvent.keyboard("{Escape}{Escape}");
    expect(input.value).toBe("");
    await userEvent.type(input, "@pronouns{Enter}");
    await userEvent.keyboard("{ArrowUp}");
    expect(input.value).toBe("@pronouns");
    expect(popup()).toBeNull();
  });

  it("completes a row that is clicked", async () => {
    const { input } = await connectedConsole();
    await userEvent.type(input, "@");
    await waitFor(() => expect(popup()).not.toBeNull());
    await userEvent.click(within(popup()!).getByRole("option", { name: /^@recycle/ }));
    expect(input.value).toBe("@recycle ");
    expect(hint()).toBe("@recycle <thing...>");
    expect(document.activeElement).toBe(input);
  });

  it("opens for any other line only on Tab, which completes at once where one command alone fits", async () => {
    const { server, log, input } = await connectedConsole();
    await userEvent.type(input, "wa");
    expect(popup()).toBeNull();
    await userEvent.keyboard("{Tab}"); // Unique match (`wave` from the social poses feature).
    expect(input.value).toBe("wave");
    await userEvent.keyboard("{Enter}");
    await within(log).findByText("You wave.");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "wave" });

    await userEvent.type(input, "lo");
    await userEvent.keyboard("{Tab}");
    expect(rows()).toEqual([
      ["l*ook", "The First Room"],
      ["l*ook [at|in|on] <thing>", "The First Room"],
    ]);
    await userEvent.keyboard("{ArrowDown}{Tab}");
    expect(input.value).toBe("look ");
    expect(input.selectionStart).toBe("look ".length);
    expect(hint()).toBe("look [at|in|on] <thing>");
    // Valid abbreviations like `l` submit verbatim for the server to resolve.
    await userEvent.clear(input);
    await userEvent.type(input, "l{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "l" });
    // With no matches, Tab performs normal focus navigation.
    await userEvent.clear(input);
    await userEvent.type(input, "xyzzy");
    await userEvent.keyboard("{Tab}");
    expect(popup()).toBeNull();
    expect(document.activeElement).not.toBe(input);
  });

  it("groups a pattern that several things offer, and asks for the list again as the room changes", async () => {
    const { server, input } = await connectedConsole();
    make(server, { parent: PET, name: "Tibbles", where: "inventory" });
    make(server, { parent: PET, name: "Rex", where: "here" });
    const before = sent(server, "GET", "/api/commands").length;
    await userEvent.type(input, "look{Enter}"); // Submitting a command triggers a command-list refresh.
    await waitFor(() => expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(before));
    const asked = sent(server, "GET", "/api/commands").length;
    await userEvent.type(input, "@lo");
    await waitFor(() => expect(rows()).toEqual([["@lock <this> with <key>", "Tibbles and Rex"]]));
    await userEvent.keyboard("{Escape}{Escape}");

    await userEvent.type(input, "north{Enter}");
    await waitFor(() => expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(asked));
    await userEvent.type(input, "lo");
    await userEvent.keyboard("{Tab}");
    await waitFor(() => expect(rows()[0]).toEqual(["l*ook", "The Garden"]));
  });

  it("offers nothing while a question waits", async () => {
    const { server, input } = await connectedConsole();
    server.socket.emit({ type: "prompt", text: "Well?", task: "t1", from: null, owner: null });
    await screen.findByRole("region", { name: "Question" });
    await userEvent.type(input, "@ex");
    expect(popup()).toBeNull();
  });
});
