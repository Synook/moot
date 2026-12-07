// Tests embedded object-reference spans (`NamedLine`) across edits, Tab completion, history, and length checks.

import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { lineSent, objectLine, renamed, standing, type NamedLine, type NameSpan } from "../../commands";
import { MOCK_BUILTINS } from "../../mock/server";
import type { ThingInReach } from "../../moot";
import { CommandLine, LINE_TOO_LONG, MAX_LINE, type CommandLineHandle } from "./CommandLine";

const LAMP = 23;
const OTHER_LAMP = 24;
const span = (start: number, words: string, id = LAMP): NameSpan => ({ start, end: start + words.length, id });
/** Build a `NamedLine` whose substring `words` at `start` references object `id`. */
const line = (text: string, start: number, words = "a brass lamp", id = LAMP): NamedLine => ({
  text,
  names: [span(start, words, id)],
});
/** Fixture for `put <this> in <container>` with caret at the end. */
const PUT = line("put a brass lamp in ", 4);
/** Fixture for `engrave <text> on <this>` with caret in the `<text>` slot (offset 8). */
const ENGRAVE = line("engrave  on a brass lamp", 12);
const ROCK: ThingInReach = { id: 7, name: "rock", aliases: [], where: "here" };

/** Render `CommandLine` with an imperative handle and mocked `onSend`. */
function renderLine({ evaluates = false, sends = true } = {}) {
  const handle = createRef<CommandLineHandle>();
  const onSend = vi.fn((_line: string, _shown: string) => sends);
  render(
    <CommandLine
      ref={handle}
      onSend={onSend}
      inputRef={createRef<HTMLElement>()}
      evaluates={evaluates}
      builtins={MOCK_BUILTINS}
      things={[ROCK]}
      onPage={() => {}}
    />,
  );
  const field = () => screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
  const fill = (named: NamedLine, caret = named.text.length) => act(() => handle.current!.fill(named, caret));
  const run = (named: NamedLine | string) => act(() => handle.current!.run(named));
  return { onSend, field, fill, run };
}

describe("a line's words that stand for an object", () => {
  it("go as the object's number, whatever they say, while they stand alone", () => {
    const look = objectLine("look", LAMP, "a brass lamp");
    expect(look).toEqual({ text: "look a brass lamp", names: [span(5, "a brass lamp")] });
    expect(lineSent(look)).toBe("look #23");
    // Object names that resemble keywords, IDs, or pronouns still resolve to `#id`.
    for (const words of ["in", "with", "#5", "Merlin", "me", "here", "a lamp in a box with #5 on it"]) {
      expect(lineSent(objectLine("put", LAMP, words))).toBe("put #23");
      expect(lineSent({ text: `put ${words} in box`, names: [span(4, words)] })).toBe("put #23 in box");
    }
    // Spans attached to adjacent letters or out of bounds are ignored and sent literally.
    const run = line("look a brass lamps", 5);
    expect(standing(run)).toEqual([]);
    expect(lineSent(run)).toBe("look a brass lamps");
    expect(lineSent(line("look xa brass lamp", 6))).toBe("look xa brass lamp");
    expect(lineSent({ text: "look", names: [span(5, "a brass lamp")] })).toBe("look");
    // Multiple spans resolve right-to-left so earlier offsets stay valid.
    const names = [span(4, "a brass lamp"), span(20, "a brass lamp", OTHER_LAMP)];
    const two = { text: "put a brass lamp in a brass lamp", names };
    expect(lineSent(two)).toBe("put #23 in #24");
  });

  it("move with an edit before or after them, and stop standing for it where an edit touches their words", () => {
    const { names } = PUT;
    expect(renamed(names, PUT.text, "put a brass lamp in the box")).toEqual(names); // Edit after span.
    expect(renamed(names, PUT.text, "drop a brass lamp in ")).toEqual([span(5, "a brass lamp")]); // Edit before span.
    expect(renamed(names, PUT.text, "a brass lamp in ")).toEqual([span(0, "a brass lamp")]); // Deletion before span.
    expect(renamed(names, PUT.text, "put a brass lamp")).toEqual(names); // Deletion after span.
    expect(renamed(names, PUT.text, "put a bras lamp in ")).toEqual([]); // Edit inside span.
    expect(renamed(names, PUT.text, "put a brass lamp, in ")).toEqual(names); // Adjacent punctuation checked by standing().
    expect(renamed(names, PUT.text, "put the lamp in ")).toEqual([]); // Edit overlapping span.
    expect(renamed(names, PUT.text, "")).toEqual([]); // Cleared input.
    expect(renamed(names, PUT.text, PUT.text)).toBe(names);
  });

  it("are kept by where they are, not by finding their words, which may be in the line twice", () => {
    const filled = line("put  in a brass lamp", 8);
    const typed = "put a brass lamp in a brass lamp"; // Same text typed into the preceding slot.
    const moved = renamed(filled.names, filled.text, typed);
    expect(moved).toEqual([span(20, "a brass lamp")]);
    expect(lineSent({ text: typed, names: moved })).toBe("put a brass lamp in #23");
    // Editing the tracked span drops it even though identical text appears earlier.
    const changed = "put a brass lamp in a brass lam";
    expect(renamed(moved, typed, changed)).toEqual([]);
    // Editing the manually typed duplicate leaves the tracked span intact.
    expect(renamed(moved, typed, "put a brass lam in a brass lamp")).toEqual([span(19, "a brass lamp")]);
  });

  it("read a letter typed beside the same letter as typed outside them, where it may be", () => {
    // Typing `a` before `a sly bug` shifts the span rather than treating it as an interior edit.
    const lock = line("@lock a sly bug with ", 6, "a sly bug", 9);
    const doubled = renamed(lock.names, lock.text, "@lock aa sly bug with ");
    expect(doubled).toEqual([span(7, "a sly bug", 9)]);
    expect(lineSent({ text: "@lock aa sly bug with ", names: doubled })).toBe("@lock aa sly bug with "); // Adjacent letter.
    const spaced = renamed(doubled, "@lock aa sly bug with ", "@lock a a sly bug with ");
    expect(lineSent({ text: "@lock a a sly bug with ", names: spaced })).toBe("@lock a #9 with ");
  });
});

describe("CommandLine, a line a name's menu filled", () => {
  it("sends the object's number where its name is, and the line as the player read it to show", async () => {
    const { onSend, field, fill } = renderLine();
    fill(ENGRAVE, 8);
    expect(field().value).toBe("engrave  on a brass lamp");
    expect([field().selectionStart, field().selectionEnd]).toEqual([8, 8]);
    await userEvent.keyboard("hello{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("engrave hello on #23", "engrave hello on a brass lamp");
    expect(field().value).toBe("");
  });

  it("keeps the name standing for its object through edits before and after it, and Tab's completions", async () => {
    const { onSend, field, fill } = renderLine();
    fill(PUT);
    await userEvent.keyboard("the box{Home}{Delete}{Delete}{Delete}drop{End}, now");
    expect(field().value).toBe("drop a brass lamp in the box, now");
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("drop #23 in the box, now", "drop a brass lamp in the box, now");

    // Tab-completing a thing before the tracked span keeps the span intact.
    fill(line("put  in a brass lamp", 8), 4);
    await userEvent.keyboard("ro{Tab}{End} gently");
    expect(field().value).toBe("put rock in a brass lamp gently");
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("put rock in #23 gently", "put rock in a brass lamp gently");
  });

  it("sends the line as typed once its name is changed, and by number once a letter run into it is out", async () => {
    const { onSend, field, fill } = renderLine();
    // Appending a letter to the tracked name sends the literal text.
    fill(PUT);
    await userEvent.type(field(), "s", { initialSelectionStart: 16, initialSelectionEnd: 16 });
    expect(field().value).toBe("put a brass lamps in ");
    await userEvent.keyboard("{End}box{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("put a brass lamps in box", "put a brass lamps in box");

    // Undoing an adjacent letter restores the tracked object span.
    fill(PUT);
    await userEvent.type(field(), "s{Backspace}", { initialSelectionStart: 16, initialSelectionEnd: 16 });
    await userEvent.keyboard("{End}box{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("put #23 in box", "put a brass lamp in box");

    // Deleting and retyping a character inside the span invalidates it permanently.
    fill(PUT);
    await userEvent.type(field(), "{Backspace}s", { initialSelectionStart: 11, initialSelectionEnd: 11 });
    expect(field().value).toBe("put a brass lamp in ");
    await userEvent.keyboard("{End}box{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("put a brass lamp in box", "put a brass lamp in box");
  });

  it("brings a line back from the history as the player read it, which acts on the same object again", async () => {
    const { onSend, field, fill, run } = renderLine();
    run(objectLine("look", LAMP, "a brass lamp"));
    run(objectLine("look", OTHER_LAMP, "a brass lamp")); // Same display name for a different ID is a distinct entry.
    fill(ENGRAVE, 8);
    await userEvent.keyboard("hello{Enter}");
    expect(onSend.mock.calls).toEqual([
      ["look #23", "look a brass lamp"],
      ["look #24", "look a brass lamp"],
      ["engrave hello on #23", "engrave hello on a brass lamp"],
    ]);

    await userEvent.keyboard("{ArrowUp}");
    expect(field().value).toBe("engrave hello on a brass lamp"); // Recalled with display name rather than #id.
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("engrave hello on #23", "engrave hello on a brass lamp");
    // Stepping further back retrieves each distinct object-bound command.
    await userEvent.keyboard("{ArrowUp}{ArrowUp}");
    expect(field().value).toBe("look a brass lamp");
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("look #24", "look a brass lamp");
    await userEvent.keyboard("{ArrowUp}{ArrowUp}{ArrowUp}{ArrowUp}"); // Step back to the first look command.
    expect(field().value).toBe("look a brass lamp");
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("look #23", "look a brass lamp");

    // Modifying a recalled object span converts it to plain text in history.
    await userEvent.keyboard("{ArrowUp}{Backspace}{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("look a brass lam", "look a brass lam");
    await userEvent.keyboard("{ArrowUp}p{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("look a brass lamp", "look a brass lamp");
  });

  it("keeps the line being typed, with its name, while going through the history; and Escape ends it", async () => {
    const { onSend, field, fill, run } = renderLine();
    run("look");
    fill(PUT);
    await userEvent.keyboard("box{ArrowUp}");
    expect(field().value).toBe("look");
    await userEvent.keyboard("{ArrowDown}");
    expect(field().value).toBe("put a brass lamp in box");
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("put #23 in box", "put a brass lamp in box");

    fill(PUT);
    await userEvent.keyboard("{Escape}");
    expect(field().value).toBe("");
    await userEvent.keyboard("put a brass lamp in box{Enter}"); // Manually typed name sends plain text.
    expect(onSend).toHaveBeenLastCalledWith("put a brass lamp in box", "put a brass lamp in box");
  });

  it("acts on the object the menu last put in, where two of the same name put in the same words", async () => {
    const { onSend, fill } = renderLine();
    fill(ENGRAVE, 8);
    fill(line("engrave  on a brass lamp", 12, "a brass lamp", OTHER_LAMP), 8);
    await userEvent.keyboard("hi{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("engrave hi on #24", "engrave hi on a brass lamp");
  });

  it("keeps a line not sent in the field, its name standing for the object, to send again", async () => {
    const { onSend, field, run } = renderLine({ sends: false });
    run(objectLine("look", LAMP, "a brass lamp"));
    expect(onSend).toHaveBeenLastCalledWith("look #23", "look a brass lamp");
    expect(field().value).toBe("look a brass lamp");
    onSend.mockReturnValue(true);
    await userEvent.click(field());
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("look #23", "look a brass lamp");
  });

  it("sends a ; line, code, as typed", async () => {
    const { onSend, fill } = renderLine({ evaluates: true });
    fill(PUT);
    await userEvent.keyboard("{Home};");
    await screen.findByTestId("eval-line");
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenLastCalledWith(";put a brass lamp in ", ";put a brass lamp in ");
  });

  it("counts the line it sends against the most the server takes, the number in place of the name", async () => {
    const { onSend, field, fill } = renderLine();
    const note = () => field().closest("form")!.previousElementSibling!.textContent;
    fill(ENGRAVE, 8);
    const words = "x".repeat(MAX_LINE - "engrave  on #23".length);
    await userEvent.paste(words);
    expect(field().value.length).toBeGreaterThan(MAX_LINE); // Display text exceeds MAX_LINE, but `#23` form fits.
    expect(note()).toBe("");
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenLastCalledWith(`engrave ${words} on #23`, `engrave ${words} on a brass lamp`);

    // Adding one more character pushes the resolved line past MAX_LINE.
    fill(ENGRAVE, 8);
    await userEvent.paste(`${words}x`);
    expect(note()).toBe(LINE_TOO_LONG);
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenCalledTimes(1);
  });
});
