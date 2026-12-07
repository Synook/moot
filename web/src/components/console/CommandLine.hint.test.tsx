// Tests for inline command-pattern hints shown above the command line after Tab completion.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { hintOf } from "../../commands";
import { ALICE } from "../../mock/server";
import { commandsAsked, mockServer, startIn } from "../../test/helpers";
import styles from "./Console.module.css";

const WHISPER = "whisper <text> to <person>";
/** Format hint parts with active slots bracketed (e.g. `whisper [<text>] to <person>`). */
const shown = (pattern: string, typed: string) =>
  hintOf(pattern, typed)?.map((p) => (p.at ? `[${p.text}]` : p.text)).join(" ") ?? null;

describe("hintOf", () => {
  it("shows the pattern while the line fits it, the slot the last word typed is in marked", () => {
    expect(shown(WHISPER, "whisper ")).toBe("whisper [<text>] to <person>");
    expect(shown(WHISPER, "whisper hi")).toBe("whisper [<text>] to <person>");
    // After "to", the next word can still extend <text> or begin <person>, so both are marked.
    expect(shown(WHISPER, "whisper hi there to ")).toBe("whisper [<text>] to [<person>]");
    expect(shown(WHISPER, "whisper hi to Mer")).toBe("whisper [<text>] to [<person>]"); // Still matches either slot.
    expect(shown(WHISPER, "whisp ")).toBeNull(); // Unmatched command prefix.
    expect(shown(WHISPER, "say hi")).toBeNull(); // Different command.
    expect(shown(WHISPER, "")).toBeNull();
    // Expand abbreviated command words and handle leading punctuation shortcuts.
    expect(shown("l*ook [at|in|on] <thing>", "l ")).toBe("look [at|in|on] [<thing>]");
    expect(shown('"<text...>', '"hi')).toBe('" [<text...>]');
  });
});

/** Render the app as Alice with a custom whisper verb and wait for command data. */
async function connected() {
  startIn("play");
  const server = mockServer({ loggedIn: "alice", roomEvents: true });
  server.obj(ALICE).verbs.whisper = {
    source: 'def whisper(text: str, person: Person):\n    """Whisper to someone here."""\n',
    commands: [WHISPER],
    owner: ALICE,
    perms: "rx",
    history: [],
  };
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  await commandsAsked(server);
  return { server, input: screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement };
}

/** Return the inline pattern hint element above the command line, or null if hidden. */
const hint = () => document.querySelector("[data-hint]");
const marked = () => Array.from(hint()?.querySelectorAll("mark") ?? []).map((m) => m.textContent);

describe("CommandLine, the pattern as a hint while it is typed", () => {
  it("keeps whisper <text> to <person> above the line as the slots are typed, and sends what was typed alone", async () => {
    const { server, input } = await connected();
    await userEvent.type(input, "whis");
    expect(hint()).toBeNull(); // Not completed yet.
    await userEvent.keyboard("{Tab}"); // Unique match completes immediately.
    expect(input.value).toBe("whisper "); // Hint stays outside the input value.
    expect(hint()!.textContent).toBe(WHISPER);
    expect(marked()).toEqual(["<text>"]);
    // Hint sits immediately above the form and is linked via aria-describedby.
    expect(hint()!.nextElementSibling).toBe(input.closest("form"));
    expect(input.getAttribute("aria-describedby")?.split(" ")).toContain(hint()!.id);
    expect(hint()!.className).toBe(styles.lineHint);

    await userEvent.type(input, "h");
    expect(input.value).toBe("whisper h"); // Typing the first argument character preserves the hint.
    expect(hint()!.textContent).toBe(WHISPER);
    await userEvent.type(input, "i there to ");
    expect(marked()).toEqual(["<text>", "<person>"]); // Both <text> and <person> are active after "to ".
    await userEvent.type(input, "Merl");
    await userEvent.keyboard("{Tab}"); // Complete the person argument.
    expect(input.value).toBe("whisper hi there to Merlin");
    expect(hint()!.textContent).toBe(WHISPER);
    await userEvent.keyboard("{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "whisper hi there to Merlin" });
    expect(hint()).toBeNull(); // Hint clears after sending.
    expect(input.getAttribute("aria-describedby")).toBeNull();
  });

  it("goes as the line stops fitting the pattern, is cleared, or comes from the history, and not before", async () => {
    const { input } = await connected();
    await userEvent.type(input, "whis");
    await userEvent.keyboard("{Tab}");
    await userEvent.type(input, "hi");
    expect(hint()).not.toBeNull();
    await userEvent.clear(input);
    expect(hint()).toBeNull();
    await userEvent.type(input, "whisper hi");
    expect(hint()).toBeNull(); // Manually typed commands without Tab do not show a hint.
    await userEvent.clear(input);
    await userEvent.type(input, "whis");
    await userEvent.keyboard("{Tab}");
    await userEvent.keyboard("{Backspace}{Backspace}x ");
    expect(input.value).toBe("whispex ");
    expect(hint()).toBeNull(); // Edited past the command word.
    await userEvent.keyboard("{Escape}");
    await userEvent.type(input, "look{Enter}");
    await userEvent.type(input, "whis");
    await userEvent.keyboard("{Tab}");
    expect(hint()).not.toBeNull();
    await userEvent.keyboard("{ArrowUp}"); // History recall clears the hint.
    expect(input.value).toBe("look");
    expect(hint()).toBeNull();
  });
});
