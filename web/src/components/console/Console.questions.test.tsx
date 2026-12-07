// Tests for verb prompts (`prompt`), prompt replies, and prompt termination (`prompt_end`) in the console.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { ALICE, MERLIN, THING } from "../../mock/server";
import { aboveCommandLine, make, mockServer, sent, startIn } from "../../test/helpers";
import { ANSWER_PLACEHOLDER, askerLabel } from "./Console";
import { PROMPT_ENDED } from "../workspace/Workspace";

/** Renders the app logged in as Alice and waits until the console connects. */
async function connectedConsole() {
  startIn("play");
  const server = mockServer({ loggedIn: "alice" });
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  const input = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
  return { server, log, input };
}

const question = () => screen.queryByRole("region", { name: "Question" });
const sphinx = { id: 40, name: "a sphinx" }; // Synthetic object ID not present in the mock server.
const bob = { id: 41, name: "Bob" };

describe("askerLabel", () => {
  it("says who asks: the object, its number and whose it is; the world for sys; no one for the player", () => {
    expect(askerLabel({ from: sphinx, owner: bob }, ALICE)).toBe("a sphinx (#40, Bob's) asks:");
    expect(askerLabel({ from: sphinx, owner: { id: ALICE, name: "Alice" } }, ALICE)).toBe(
      "a sphinx (#40, yours) asks:",
    );
    expect(askerLabel({ from: sphinx, owner: null }, ALICE)).toBe("a sphinx (#40) asks:");
    const sys = { id: 0, name: "The System Object" };
    expect(askerLabel({ from: sys, owner: { id: MERLIN, name: "Merlin" } }, ALICE)).toBe("The world asks:");
    expect(askerLabel({ from: { id: ALICE, name: "Alice" }, owner: { id: ALICE, name: "Alice" } }, ALICE)).toBeNull();
    expect(askerLabel({ from: null, owner: null }, ALICE)).toBeNull();
    // Prompts from the player's own command sets omit the asker label; other command sets include it.
    const building = { id: 14, name: "building commands" };
    const merlin = { id: MERLIN, name: "Merlin" };
    expect(askerLabel({ from: building, owner: merlin }, ALICE, [building.id])).toBeNull();
    expect(askerLabel({ from: building, owner: merlin }, ALICE)).toBe("building commands (#14, Merlin's) asks:");
  });
});

describe("Console, questions", () => {
  it("shows a question above the command line, with who asks it, and says the next line answers it", async () => {
    const { server, input } = await connectedConsole();
    expect(question()).toBeNull();
    expect(input.placeholder).toBe("");
    server.socket.emit({ type: "prompt", text: "What walks on four legs?", task: "t1", from: sphinx, owner: bob });
    const block = await screen.findByRole("region", { name: "Question" });
    expect(block.textContent).toBe("a sphinx (#40, Bob's) asks:What walks on four legs?");
    expect(within(block).getByText("a sphinx (#40, Bob's) asks:")).toBeDefined();
    expect(input.placeholder).toBe(ANSWER_PLACEHOLDER);
    // Rendered above the command line, not inside the transcript.
    const form = input.closest("form")!;
    expect(aboveCommandLine(form)).toBe(block);
    expect(within(screen.getByRole("log", { name: "The world" })).queryByText("What walks on four legs?")).toBeNull();
  });

  it("shows only the question when the player's own verb asks it", async () => {
    const { server } = await connectedConsole();
    const alice = { id: ALICE, name: "Alice" };
    server.socket.emit({ type: "prompt", text: "Sure?", task: "t1", from: alice, owner: alice });
    expect((await screen.findByRole("region", { name: "Question" })).textContent).toBe("Sure?");
  });

  it("shows only the question when a command set of the player's asks it, as her own command does", async () => {
    const { server } = await connectedConsole();
    // Wait for /api/commands so the client knows Alice has the building command set.
    await waitFor(() => expect(sent(server, "GET", "/api/commands").length).toBeGreaterThan(0));
    const building = { id: server.buildingId, name: "building commands" };
    const merlin = { id: MERLIN, name: "Merlin" };
    server.socket.emit({ type: "prompt", text: "Sure?", task: "t1", from: building, owner: merlin });
    const block = await screen.findByRole("region", { name: "Question" });
    await waitFor(() => expect(block.textContent).toBe("Sure?"));
  });

  it("asks before @recycle recycles, takes the next line as the answer, and ends the question", async () => {
    const { server, log, input } = await connectedConsole();
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    await userEvent.type(input, "@recycle lamp{Enter}");
    const asked = `Recycle a lamp (#${lamp.id}) for good? Type yes to recycle it.`;
    expect((await screen.findByRole("region", { name: "Question" })).textContent).toBe(asked);
    expect(input.placeholder).toBe(ANSWER_PLACEHOLDER);

    await userEvent.type(input, "yes{Enter}");
    // The reply is logged after its question in the transcript.
    const answer = await within(log).findByText("› yes");
    expect(answer.parentElement!.textContent).toBe(`${asked} › yes`);
    expect(answer.parentElement!.className).toMatch(/answer/);
    await within(log).findByText(`You recycle a lamp (#${lamp.id}).`);
    expect(question()).toBeNull();
    expect(input.placeholder).toBe("");
    expect(server.objects.has(lamp.id)).toBe(false);
    expect(server.socket.sent).toEqual([
      { type: "command", line: "@recycle lamp" },
      { type: "command", line: "yes" },
    ]);
    // Subsequent input is handled as a normal command again.
    await userEvent.type(input, "look{Enter}");
    expect(await within(log).findByText("› look")).toBeDefined();
  });

  it("keeps what it recycles when the answer is no, and when the question is aborted", async () => {
    const { server, log, input } = await connectedConsole();
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    await userEvent.type(input, "@recycle lamp{Enter}");
    await screen.findByRole("region", { name: "Question" });
    await userEvent.type(input, "no{Enter}");
    await within(log).findByText(`You keep a lamp (#${lamp.id}).`);
    await userEvent.type(input, "@recycle lamp{Enter}");
    await screen.findByRole("region", { name: "Question" });
    await userEvent.type(input, "@abort{Enter}");
    await waitFor(() => expect(within(log).getAllByText(`You keep a lamp (#${lamp.id}).`)).toHaveLength(2));
    expect(question()).toBeNull();
    expect(server.objects.has(lamp.id)).toBe(true);
  });

  it("takes the question away at its end, on any connection, saying why when no answer came", async () => {
    const { server, log } = await connectedConsole();
    server.socket.emit({ type: "prompt", text: "Well?", task: "t1", from: sphinx, owner: bob });
    await screen.findByRole("region", { name: "Question" });
    server.socket.emit({ type: "prompt_end", task: "t1", reason: "answered" }); // Answered in another tab.
    await waitFor(() => expect(question()).toBeNull());

    server.socket.emit({ type: "prompt", text: "Well?", task: "t2", from: sphinx, owner: bob });
    await screen.findByRole("region", { name: "Question" });
    server.socket.emit({ type: "prompt_end", task: "t2", reason: "timeout" });
    await within(log).findByText(PROMPT_ENDED.timeout!);
    expect(question()).toBeNull();
    server.socket.emit({ type: "prompt", text: "Well?", task: "t3", from: sphinx, owner: bob });
    await screen.findByRole("region", { name: "Question" });
    server.socket.emit({ type: "prompt_end", task: "t3", reason: "killed" });
    await within(log).findByText(PROMPT_ENDED.killed!);
    expect(question()).toBeNull();
  });

  it("keeps the questions open by task: one sent again does not hide a newer one", async () => {
    const { server } = await connectedConsole();
    const old = { type: "prompt", text: "The old question?", task: "old", from: sphinx, owner: bob };
    server.socket.emit(old);
    server.socket.emit({ type: "prompt", text: "The new question?", task: "new", from: sphinx, owner: bob });
    server.socket.emit(old); // Replayed prompt from buffer.
    const block = await screen.findByRole("region", { name: "Question" });
    await waitFor(() => expect(within(block).getByText("The new question?")).toBeDefined());
    server.socket.emit({ type: "prompt_end", task: "new", reason: "answered" });
    await waitFor(() => expect(within(block).getByText("The old question?")).toBeDefined());
    server.socket.emit({ type: "prompt_end", task: "old", reason: "answered" });
    await waitFor(() => expect(question()).toBeNull());
  });

  it("is asked again on a new connection while the question waits", async () => {
    const { server, log, input } = await connectedConsole();
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    await userEvent.type(input, "@recycle lamp{Enter}");
    await screen.findByRole("region", { name: "Question" });
    const first = server.socket;
    first.drop(); // Dropping the connection triggers reconnect, and the gateway re-sends the active prompt.
    await waitFor(() => expect(server.sockets.length).toBeGreaterThan(1), { timeout: 3000 });
    await waitFor(() => expect(within(log).getAllByText(`Connected as Alice (#${ALICE}).`)).toHaveLength(2), {
      timeout: 3000,
    });
    const block = await screen.findByRole("region", { name: "Question" });
    expect(block.textContent).toBe(`Recycle a lamp (#${lamp.id}) for good? Type yes to recycle it.`);
    await userEvent.type(input, "yes{Enter}");
    await within(log).findByText(`You recycle a lamp (#${lamp.id}).`);
    expect(question()).toBeNull();
  });
});
