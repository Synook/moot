// Tests lazy loading of the CodeMirror eval chunk on the first `;` command and cursor handoff.

import { EditorView } from "@codemirror/view";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { MOCK_BUILTINS } from "../../mock/server";
import type { ThingInReach } from "../../moot";
import { CommandLine } from "./CommandLine";

// Defer the editor chunk import until released by the test, tracking load count.
const chunk = vi.hoisted(() => {
  let release = () => {};
  const here = new Promise<void>((resolve) => (release = resolve));
  return { asked: 0, here, release: () => release() };
});
vi.mock("../../editor/editor", async (importOriginal) => {
  chunk.asked += 1;
  await chunk.here;
  return importOriginal();
});

const ROCK: ThingInReach = { id: 7, name: "rock", aliases: [], where: "here" };

/** Return the active command input (plain `<input>` or CodeMirror content). */
const commandLine = () => screen.getByRole("textbox", { name: "Command" });

describe("CommandLine, while the code editor's chunk loads", () => {
  it("keeps a ; line in the plain field, sending it, until the code editor takes it, with its cursor", async () => {
    const onSend = vi.fn((_line: string, _shown: string) => true);
    const inputRef = createRef<HTMLElement>();
    render(
      <CommandLine
        onSend={onSend}
        inputRef={inputRef}
        evaluates
        builtins={MOCK_BUILTINS}
        things={[ROCK]}
        onPage={() => {}}
      />,
    );
    await userEvent.type(commandLine(), "get ro{Tab}{Enter}");
    expect(onSend).toHaveBeenLastCalledWith("get rock", "get rock");
    expect(chunk.asked).toBe(0); // Plain commands do not trigger the editor chunk.

    // While the chunk is loading, `;` commands still submit from the plain input.
    await userEvent.type(commandLine(), ";1 + 2{Enter}");
    expect(onSend).toHaveBeenLastCalledWith(";1 + 2", ";1 + 2");
    await waitFor(() => expect(chunk.asked).toBe(1));

    // In eval mode before the chunk loads, Tab moves focus instead of completing objects.
    await userEvent.type(commandLine(), ";x = ro{Tab}");
    const field = commandLine() as HTMLInputElement;
    expect(field.tagName).toBe("INPUT");
    expect(field.value).toBe(";x = ro");
    expect(document.activeElement).not.toBe(field);
    // Refocusing the plain input preserves editing and caret position.
    await userEvent.type(field, "{ArrowLeft}{ArrowLeft}0");
    expect([field.value, field.selectionStart]).toEqual([";x = 0ro", 6]);
    expect(inputRef.current).toBe(field);

    // Once loaded, CodeMirror takes over with the same text, caret offset, and focus.
    chunk.release();
    await screen.findByTestId("eval-line");
    const view = EditorView.findFromDOM(commandLine())!;
    expect(view.state.doc.toString()).toBe(";x = 0ro");
    expect(view.state.selection.main.head).toBe(6);
    expect(view.hasFocus).toBe(true);
    expect(inputRef.current).toBe(view.contentDOM);
    await userEvent.keyboard(".5{Enter}");
    expect(onSend).toHaveBeenLastCalledWith(";x = 0.5ro", ";x = 0.5ro");
    expect(chunk.asked).toBe(1);
  });
});
