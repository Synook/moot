// Tests interactive disambiguation choice buttons on both parser errors (in the transcript)
// and verb `which()` prompts (above the command line).

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { choiceAnswer } from "../../commands";
import { ALICE, THING, whichText, type MockServer } from "../../mock/server";
import { parseEvent, type OfferedCommand } from "../../moot";
import { make, mockServer, startIn } from "../../test/helpers";
import { openQuestion, type Line } from "./Console";

const ref = (id: number, name: string) => ({ id, name });
const brass = ref(12, "a brass key");
const silver = ref(13, "a small silver key");

describe("the choices of a question of which", () => {
  it("come on the parser's error event and on which()'s prompt, and on no other event", () => {
    const choices = [brass, silver];
    const text = whichText("key", choices);
    expect(parseEvent({ type: "error", text, choices })).toEqual({ type: "error", text, choices });
    const prompt = { type: "prompt", text, task: "t1", from: null, owner: null, choices };
    expect(parseEvent(prompt)).toEqual({ type: "prompt", prompt: { text, task: "t1", from: null, owner: null, choices } });
    // Plain text events strip `choices` so untrusted verb output cannot forge choice buttons.
    expect(parseEvent({ type: "text", text, run: 3, choices })).toEqual({ type: "text", text, run: 3 });
    expect(parseEvent({ type: "text", text, choices })).toEqual({ type: "text", text });
    // Ignore malformed choice arrays (fewer than two distinct named items).
    for (const bad of [[brass], [brass, brass], [brass, { id: 14 }], [brass, { id: "14", name: "x" }], "both", null]) {
      expect(parseEvent({ type: "error", text, choices: bad })).toEqual({ type: "error", text });
    }
  });

  it("answer by the name, where it names that thing alone to the parser, and else by its number", () => {
    const look: OfferedCommand = { pattern: "l*ook [at|in|on] <thing>", object: ref(3, "room"), scope: "room", description: "" };
    expect(choiceAnswer(silver, [brass, silver])).toBe("a small silver key");
    expect(choiceAnswer(ref(14, "Bob"), [ref(14, "Bob"), ref(15, "Bobby")])).toBe("Bob");
    // Identical or article-equivalent names fall back to `#id`.
    expect(choiceAnswer(ref(16, "a key"), [ref(16, "a key"), ref(17, "a key")])).toBe("#16");
    expect(choiceAnswer(ref(16, "a key"), [ref(16, "a key"), ref(17, "the key")])).toBe("#16");
    // Alias collision with another candidate falls back to `#id`.
    const things = [{ id: 17, name: "a red ball", aliases: ["a key"], where: "here" as const }];
    expect(choiceAnswer(ref(16, "a key"), [ref(16, "a key"), ref(17, "a red ball")], [], things)).toBe("#16");
    // Names ambiguous to the parser (command word, index, ordinal, pronoun, possessive, `#id`) fall back to `#id`.
    expect(choiceAnswer(ref(18, "look glass"), [ref(18, "look glass"), brass], [look])).toBe("#18");
    expect(choiceAnswer(ref(19, "2"), [ref(19, "2"), brass])).toBe("#19");
    expect(choiceAnswer(ref(19, "the second"), [ref(19, "the second"), brass])).toBe("#19");
    expect(choiceAnswer(ref(19, "it"), [ref(19, "it"), brass])).toBe("#19");
    expect(choiceAnswer(ref(19, "Bob's hat"), [ref(19, "Bob's hat"), brass])).toBe("#19");
    expect(choiceAnswer(ref(19, "#4"), [ref(19, "#4"), brass])).toBe("#19");
  });

  it("are open on the newest line that asks, until the player sends a line", () => {
    const asks: Line = { id: 2, kind: "error", text: "Which?", choices: [brass, silver] };
    expect(openQuestion([{ id: 1, kind: "echo", text: "› take key" }, asks])).toBe(2);
    expect(openQuestion([asks, { id: 3, kind: "text", text: "Bob arrives." }])).toBe(2); // Incoming world text keeps it open.
    expect(openQuestion([asks, { id: 3, kind: "echo", text: "› 1" }])).toBeUndefined();
    expect(openQuestion([asks, { id: 3, kind: "answer", text: "yes", question: "?" }])).toBeUndefined();
    expect(openQuestion([{ id: 1, kind: "error", text: "I see no key here." }])).toBeUndefined();
  });
});

/** Render the app as Alice with a brass key and a small silver key in the room. */
async function keysHere(change?: (server: MockServer) => void) {
  startIn("play");
  const server = mockServer({ loggedIn: "alice", roomEvents: true });
  const keys = [
    make(server, { parent: THING, name: "a brass key", where: "here" }),
    make(server, { parent: THING, name: "a small silver key", where: "here" }),
  ];
  change?.(server);
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  const input = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
  return { server, log, input, brass: keys[0].id, silver: keys[1].id };
}

const choices = () => screen.queryAllByRole("group", { name: "Choices" });
const buttons = () => within(choices()[0]).getAllByRole("button").map((b) => b.textContent);

/** Press Shift+Tab from the command line until focus reaches the button labeled `name`. */
async function tabBackTo(name: string) {
  for (let i = 0; i < 10 && document.activeElement?.textContent !== name; i++) await userEvent.tab({ shift: true });
  expect(document.activeElement?.textContent).toBe(name);
}

describe("Console, the parser's question of which", () => {
  it("shows a button for each thing, under the question, and a click answers as typing would", async () => {
    const { server, log, input, silver } = await keysHere();
    await userEvent.type(input, "take key{Enter}");
    const asked = await within(log).findByText(/^Which "key" do you mean/);
    expect(choices()).toHaveLength(1);
    const group = choices()[0];
    expect(asked.parentElement!.contains(group)).toBe(true); // Rendered inside the error block.
    expect(buttons()).toEqual(["a brass key", "a small silver key"]); // Distinct names omit `#id`.
    await userEvent.click(within(group).getByRole("button", { name: "a small silver key" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "a small silver key" });
    expect(within(log).getByText("› a small silver key")).toBeDefined(); // Echoed like a typed command.
    await within(log).findByText("You take a small silver key.");
    expect(server.obj(silver).location).toBe(ALICE);
    expect(choices()).toEqual([]); // Buttons clear once answered; transcript text remains.
    expect(document.activeElement).toBe(input); // Mouse click restores command input focus.
  });

  it("is reached by the keyboard, as the exits are, and answers with Enter", async () => {
    const { server, log, input, brass } = await keysHere();
    await userEvent.type(input, "take key{Enter}");
    await within(log).findByText(/^Which "key" do you mean/);
    await tabBackTo("a brass key");
    await userEvent.keyboard("{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "a brass key" });
    await within(log).findByText("You take a brass key.");
    expect(server.obj(brass).location).toBe(ALICE);
    expect(choices()).toEqual([]);
  });

  it("goes as any other line is sent, which the question lasts for, and a newer question replaces it", async () => {
    const { log, input } = await keysHere();
    await userEvent.type(input, "take key{Enter}");
    await within(log).findByText(/^Which "key" do you mean/);
    expect(choices()).toHaveLength(1);
    await userEvent.type(input, "look{Enter}"); // Sending another command dismisses the open choices.
    await waitFor(() => expect(choices()).toEqual([]));
    await userEvent.type(input, "take key{Enter}");
    await userEvent.type(input, "take key{Enter}");
    await waitFor(() => expect(within(log).getAllByText(/^Which "key" do you mean/)).toHaveLength(3));
    expect(choices()).toHaveLength(1); // Only the newest disambiguation shows buttons.
    const newest = within(log).getAllByText(/^Which "key" do you mean/).at(-1)!;
    expect(newest.parentElement!.contains(choices()[0])).toBe(true);
  });

  it("gives two of one name each its number, and answers with the number, which names it alone", async () => {
    let twin = 0;
    const { server, log, input } = await keysHere((s) => {
      twin = make(s, { parent: THING, name: "a brass key", where: "inventory" }).id;
    });
    await userEvent.type(input, "drop key{Enter}"); // Matches the inventory key plus two in the room.
    await within(log).findByText(/^Which "key" do you mean/);
    expect(buttons().filter((b) => b!.startsWith("a brass key"))).toHaveLength(2);
    expect(buttons()).toContain(`a brass key #${twin}`);
    await userEvent.click(within(choices()[0]).getByRole("button", { name: `a brass key #${twin}` }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: `#${twin}` });
    expect(within(log).getByText(`› #${twin}`)).toBeDefined();
  });

  it("shows none for text a verb tells, whatever it says, nor for an error that asks nothing", async () => {
    const { server, log } = await keysHere();
    const text = whichText("key", [brass, silver]);
    server.socket.emit({ type: "text", text, run: 50, choices: [brass, silver] });
    server.socket.emit({ type: "error", text: 'I see no "zebra" here.' });
    await within(log).findByText('I see no "zebra" here.');
    expect(within(log).getByText(text)).toBeDefined();
    expect(choices()).toEqual([]);
  });
});

describe("Console, a verb's question of which (which())", () => {
  it("shows the choices under the question above the command line, and a tap answers it", async () => {
    const { server, log, input, silver } = await keysHere();
    await userEvent.type(input, "@recycle key{Enter}"); // `@recycle` prompts via `which()`.
    const block = await screen.findByRole("region", { name: "Question" });
    expect(within(block).getByText(/^Which "key" do you mean/)).toBeDefined();
    const group = within(block).getByRole("group", { name: "Choices" });
    expect(within(group).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "a brass key",
      "a small silver key",
    ]);
    await userEvent.click(within(group).getByRole("button", { name: "a small silver key" }));
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "a small silver key" });
    // Follow-up confirmation prompt appears without choice buttons.
    await within(log).findByText("› a small silver key");
    const whether = await screen.findByText(`Recycle a small silver key (#${silver}) for good? Type yes to recycle it.`);
    expect(within(screen.getByRole("region", { name: "Question" })).queryByRole("group", { name: "Choices" })).toBeNull();
    expect(whether).toBeDefined();
    await userEvent.type(input, "yes{Enter}");
    await within(log).findByText(`You recycle a small silver key (#${silver}).`);
  });

  it("is reached by the keyboard, and goes as the question is cancelled", async () => {
    const { server, input } = await keysHere();
    await userEvent.type(input, "@recycle key{Enter}");
    const block = await screen.findByRole("region", { name: "Question" });
    expect(within(block).getByRole("group", { name: "Choices" })).toBeDefined();
    await tabBackTo("a brass key");
    expect(block.contains(document.activeElement)).toBe(true);
    await userEvent.keyboard("{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "a brass key" });
    await screen.findByText(/^Recycle a brass key/);
    await userEvent.type(input, "@abort{Enter}");
    await waitFor(() => expect(screen.queryByRole("region", { name: "Question" })).toBeNull());
    // Aborting while choices are open clears the choice group.
    await userEvent.type(input, "@recycle key{Enter}");
    await screen.findByRole("group", { name: "Choices" });
    await userEvent.type(input, "@abort{Enter}");
    await waitFor(() => expect(choices()).toEqual([]));
  });
});
